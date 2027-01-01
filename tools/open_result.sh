#!/bin/sh
# Opens a locked result: open_result.sh RESULT_DIR PRIVATE_KEY NEW_DIR
set -eu
mkdir "$3"
key=$(mktemp); trap 'rm -f "$key"' EXIT
openssl pkeyutl -decrypt -inkey "$2" -pkeyopt rsa_padding_mode:oaep -pkeyopt rsa_oaep_md:sha256 -in "$1/full.key.enc" -out "$key"
openssl enc -d -aes-256-ctr -pbkdf2 -iter 100000 -in "$1/full.tar.gz.enc" -pass "file:$key" | tar -xz -C "$3"
