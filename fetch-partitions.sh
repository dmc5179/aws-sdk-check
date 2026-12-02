#!/usr/bin/env bash
# fetch-partitions.sh <scan.tsv>...
#
# Download the partition table of every AWS SDK version named in the scan results, if it isn't
# cached in partitions/ yet. These are the files the SDKs compile in to map a region to its
# partition (DNS suffix, signing region):
#   v2: github.com/aws/aws-sdk-go-v2 @ <ver>  internal/endpoints/awsrulesfn/partitions.json
#   v1: github.com/aws/aws-sdk-go    @ <ver>  aws/endpoints/defaults.go
# Public GitHub content; nothing about this project is sent.
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
mkdir -p "$HERE/partitions"
cat "$@" | awk -F'\t' '{print $3"\n"$4}' | sed -n 's/^\(v2core\|v1\)=\(v[0-9][^ ]*\)$/\1 \2/p' | sort -u |
while read -r kind ver; do
  case $kind in
    v2core) f=$HERE/partitions/v2-$ver.json
            url=https://raw.githubusercontent.com/aws/aws-sdk-go-v2/$ver/internal/endpoints/awsrulesfn/partitions.json ;;
    v1)     f=$HERE/partitions/v1-$ver-defaults.go
            url=https://raw.githubusercontent.com/aws/aws-sdk-go/$ver/aws/endpoints/defaults.go ;;
  esac
  [ -s "$f" ] && continue
  echo "fetching $kind $ver"
  curl -fsSL "$url" -o "$f.tmp" && mv "$f.tmp" "$f" || { rm -f "$f.tmp"; echo "  FAILED: $url" >&2; }
done
