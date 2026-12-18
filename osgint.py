#!/usr/bin/env python3
# File name          : osgint.py
# Author             : Hippie (@hippiiee_)
# Date created       : 21 Aug 2022

import argparse
import base64
import binascii
import hashlib
import io
import json
import re
import sys

import requests

version_number = "1.1.0"

banner = f"""\x1b[0;33m
 .d88888b.                    d8b          888
d88P" "Y88b                   Y8P          888
888     888                                888
888     888 .d8888b   .d88b.  888 88888b.  888888
888     888 88K      d88P"88b 888 888 "88b 888
888     888 "Y8888b. 888  888 888 888  888 888
Y88b. .d88P      X88 Y88b 888 888 888  888 Y88b.
 "Y88888P"   88888P'  "Y88888 888 888  888  "Y888
                          888  \x1b[1;33mv{version_number}\x1b[0;33m
                     Y8b d88P
                      "Y88P"
\x1b[0;1;3mBy Hippie\x1b[0;33m | \x1b[0;1mhttps://twitter.com/hiippiiie\x1b[0m
"""

jsonOutput = {}
fileJsonOutput = {}
Output = []
emailOutput = []

TARGET_KEYS = {
    "login",
    "id",
    "avatar_url",
    "name",
    "blog",
    "location",
    "twitter_username",
    "email",
    "company",
    "bio",
    "public_gists",
    "public_repos",
    "followers",
    "following",
    "created_at",
    "updated_at",
}


def iterGithubResults(url, **params):
    while url:
        response = requests.get(url, params=params, timeout=15)
        if response.status_code != 200:
            return
        yield from response.json()
        url = response.links.get("next", {}).get("url")
        params = None


def findReposFromUsername(username):
    repos = iterGithubResults(
        f"https://api.github.com/users/{username}/repos",
        per_page=100,
        sort="pushed",
    )
    return [repo["name"] for repo in repos if not repo.get("fork")]


def findEmailFromContributor(username, repo, contributor):
    commits = iterGithubResults(
        f"https://api.github.com/repos/{username}/{repo}/commits",
        author=contributor,
        per_page=100,
    )
    for commit in commits:
        author = commit["commit"].get("author") or {}
        email = author.get("email")
        if email:
            emailOutput.append(email)


def findEmailFromUsername(username):
    repos = findReposFromUsername(username)
    for repo in repos:
        findEmailFromContributor(username, repo, username)


def primary_key_id(data):
    """Read the leading public-key packet and compute its ID (RFC 9580 §5.5.4)."""
    if len(data) < 2:
        return None
    tag, size = data[:2]
    offset = 2
    if tag == 0xC6:  # OpenPGP packet format, tag 6
        if size == 255:
            size = int.from_bytes(data[2:6], "big")
            offset = 6
        elif size >= 224:
            return None  # Partial lengths are not valid for key packets.
        elif size >= 192:
            if len(data) < 3:
                return None
            size = (size - 192) * 256 + data[2] + 192
            offset = 3
    elif tag in (0x98, 0x99, 0x9A):  # Legacy format, tag 6
        offset = 1 + (1 << (tag & 3))
        size = int.from_bytes(data[1:offset], "big")
    else:
        return None

    packet = data[offset:offset + size]
    if len(packet) != size or size <= 6:
        return None
    if packet[0] == 4 and size <= 65535:
        framed = b"\x99" + size.to_bytes(2, "big") + packet
        return hashlib.sha1(framed, usedforsecurity=False).hexdigest()[-16:]
    if packet[0] == 6 and size > 10 and int.from_bytes(packet[6:10], "big") == size - 10:
        framed = b"\x9b" + size.to_bytes(4, "big") + packet
        return hashlib.sha256(framed).hexdigest()[:16]
    return None


def decode_public_key(armor):
    _, begin, rest = armor.partition("-----BEGIN PGP PUBLIC KEY BLOCK-----")
    body, end, _ = rest.partition("-----END PGP PUBLIC KEY BLOCK-----")
    if not begin or not end:
        return b""
    lines = body.strip().splitlines()
    if lines and lines[-1].startswith("="):  # Optional ASCII armor checksum
        lines.pop()
    while lines and ":" in lines[0]:
        lines.pop(0)
    try:
        return base64.b64decode("".join(lines), validate=True)
    except (binascii.Error, ValueError):
        return b""


def findPublicKeysFromUsername(username, batch=False):
    result = fileJsonOutput[username] if batch else jsonOutput
    gpg_response = requests.get(f"https://github.com/{username}.gpg")
    ssh_response = requests.get(f"https://github.com/{username}.keys")

    if (
        gpg_response.status_code == 200
        and gpg_response.text.strip()
        and "hasn't uploaded any GPG keys" not in gpg_response.text
    ):
        Output.append(f"[+] GPG_keys : https://github.com/{username}.gpg")
        result["GPG_keys"] = f"https://github.com/{username}.gpg"
        b64 = decode_public_key(gpg_response.text)
        keyid = primary_key_id(b64)
        if keyid is None:
            result["GPG_warning"] = "Invalid or unsupported OpenPGP public key"
            Output.append(f"[-] {result['GPG_warning']}")
        else:
            Output.append(f"[+] GPG_key_id : {keyid}")
            result["GPG_key_id"] = keyid
            emails = re.findall(
                r"[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+", b64.decode("Latin-1")
            )
            emailOutput.extend(emails)
    if ssh_response.status_code == 200 and ssh_response.text.strip():
        Output.append(f"[+] SSH_keys : https://github.com/{username}.keys")
        result["SSH_keys"] = f"https://github.com/{username}.keys"


def findInfoFromUsername(username, batch=False):
    if batch:
        fileJsonOutput[username] = {}
    result = fileJsonOutput[username] if batch else jsonOutput
    url = f"https://api.github.com/users/{username}"
    try:
        response = requests.get(url)
    except requests.RequestException as error:
        result["error"] = f"GitHub API request failed: {error}"
        return False

    if response.status_code == 200:
        data_keys = response.json()
        for key, value in data_keys.items():
            if key in TARGET_KEYS and value is not None and value != "":
                if key == "email":
                    emailOutput.append(value)
                result[key] = value
                Output.append(f"[+] {key} : {value}")
        if "public_gists" in result:
            result["public_gists_count"] = result["public_gists"]
        result["public_gists"] = f"https://gist.github.com/{username}"
        Output.append(f"[+] public_gists : https://gist.github.com/{username}")
        return True

    if response.status_code == 404:
        result["error"] = "username does not exist"
    else:
        result["error"] = (
            f"GitHub API request failed with status {response.status_code}"
        )
    return False


def findUsernameFromEmail(email):
    response = requests.get("https://api.github.com/search/users", params={"q": email})
    if response.status_code != 200:
        error = f"GitHub API request failed with status {response.status_code}"
        jsonOutput["error"] = error
        Output.append(f"[-] {error}")
        return
    users = response.json().get("items", [])
    if users:
        username = users[0]["login"]
        Output.append(f"[+] username : {username}")
        jsonOutput["username"] = username
    else:
        Output.append("[-] username : Not found")
        jsonOutput["username"] = "Not found"


def clearScanState():
    Output.clear()
    emailOutput.clear()
    jsonOutput.clear()


def findInfoFromFile(input_path, output_path="output.json", *, json_mode=False):
    fileJsonOutput.clear()
    with open(input_path, "r", encoding="utf-8") as file:
        for username in file:
            username = username.strip()
            if not username:
                continue

            clearScanState()
            username_exists = findInfoFromUsername(username, batch=True)
            if username_exists:
                fullScan(username, batch=True, json_mode=True)

    with open(output_path, "w", encoding="utf-8") as output:
        json.dump(fileJsonOutput, output, sort_keys=True, indent=4)
        output.write("\n")
    print(json.dumps(fileJsonOutput, sort_keys=True, indent=4))
    if not json_mode:
        print(f"[*] Saved results to {output_path}")


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        prog=sys.argv[0], formatter_class=argparse.ArgumentDefaultsHelpFormatter
    )
    inputs = parser.add_mutually_exclusive_group()
    inputs.add_argument(
        "-u", "--username", default=None, help="GitHub username to search for"
    )
    inputs.add_argument(
        "-e",
        "--email",
        default=None,
        help="Email to use when searching for a GitHub username",
    )
    inputs.add_argument(
        "-i",
        "--input",
        default=None,
        help="Text file containing one GitHub username per line; saves JSON results to output.json",
    )
    parser.add_argument(
        "--json", default=False, action="store_true", help="Return a json output"
    )
    args = parser.parse_args(argv)

    return args


def fullScan(username, batch=False, json_mode=False):
    findEmailFromUsername(username)
    findPublicKeysFromUsername(username, batch)
    if json_mode:
        if batch:
            fileJsonOutput[username]["email"] = sorted(set(emailOutput))
        else:
            jsonOutput["email"] = sorted(set(emailOutput))
            print(json.dumps(jsonOutput, sort_keys=True, indent=4))
    else:
        for data in Output:
            print(data)
        if emailOutput:
            print("[+] email :", end="")
            for email in sorted(set(emailOutput)):
                print(f" {email}", end="")
            print()


def validateInput(args):
    if args.username:
        username_exists = findInfoFromUsername(args.username)
        if username_exists:
            fullScan(args.username, json_mode=args.json)
        else:
            if args.json:
                print(json.dumps(jsonOutput, sort_keys=True, indent=4))
            else:
                print(jsonOutput["error"])
    elif args.input:
        findInfoFromFile(args.input, json_mode=args.json)
    elif args.email:
        findUsernameFromEmail(args.email)
        if args.json:
            print(json.dumps(jsonOutput, sort_keys=True, indent=4))
        else:
            for data in Output:
                print(data)
    else:
        print("Help: ./osgint -h")
        sys.exit(1)


def main(argv=None):
    args = parse_args(argv)
    if not args.json:
        if isinstance(sys.stdout, io.TextIOWrapper):
            sys.stdout.reconfigure(errors="backslashreplace")
        print(banner)
    validateInput(args)


if __name__ == "__main__":
    main()
