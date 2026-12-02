#!/usr/bin/env bash
# scan.sh <ocp-version> [tag...]
#
# Record the AWS SDK for Go versions built into the AWS-facing images of an OpenShift release.
# For each image: extract it, run `go version -m` on every file over 2 MB, and record the
# aws-sdk-go-v2 core module and the v1 aws-sdk-go module. Output: results/ocp-<version>.tsv
# (tag, binary path, v2core=<ver>, v1=<ver>), one row per binary that embeds an SDK.
#
# With tags after the version, scan only those images and merge them into the existing TSV
# (for example `scan.sh 4.22.22 rhel-coreos`, which is large and not scanned by default).
#
# Environment:
#   PULL_SECRET  registry auth file (default: $REGISTRY_AUTH_FILE, else ${XDG_RUNTIME_DIR}/containers/auth.json).
#                Never printed.
#   OC           oc binary (default: oc on PATH)
#   RELEASE      release image (default quay.io/openshift-release-dev/ocp-release:<version>-x86_64)
set -u
V=${1:?usage: scan.sh <ocp-version> [tag...]}; shift
HERE=$(cd "$(dirname "$0")" && pwd)
AUTH=${PULL_SECRET:-${REGISTRY_AUTH_FILE:-${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/containers/auth.json}}
OC=${OC:-oc}
REL=${RELEASE:-quay.io/openshift-release-dev/ocp-release:${V}-x86_64}
OUT=$HERE/results/ocp-$V.tsv
mkdir -p "$HERE/results"

# Release image tags for components that call AWS APIs. Keep in sync with components: in
# support-data.yaml. rhel-coreos (Ignition) is opt-in because the image is several GB.
DEFAULT_TAGS="installer cli aws-cloud-controller-manager aws-cluster-api-controllers aws-machine-controllers
aws-ebs-csi-driver aws-ebs-csi-driver-operator aws-pod-identity-webhook aws-kms-encryption-provider
cloud-credential-operator cloud-network-config-controller cluster-ingress-operator
cluster-image-registry-operator docker-registry machine-config-operator aws-karpenter-provider-aws
aws-node-termination-handler"

if [ $# -gt 0 ]; then TAGS="$*"; else TAGS=$DEFAULT_TAGS; : > "$OUT"; fi
TMP_OUT=$(mktemp)

for t in $TAGS; do
  img=$("$OC" adm release info --registry-config "$AUTH" "$REL" --image-for="$t" 2>/dev/null) \
    || { echo -e "$t\t-\tnot in release" >> "$TMP_OUT"; continue; }
  d=$(mktemp -d /tmp/sdkscan.XXXX)
  "$OC" image extract --registry-config "$AUTH" "$img" --path /:"$d" --confirm \
    --filter-by-os linux/amd64 >/dev/null 2>&1 || true
  found=0
  while IFS= read -r f; do
    info=$(go version -m "$f" 2>/dev/null) || continue
    core=$(printf '%s\n' "$info" | awk '$2=="github.com/aws/aws-sdk-go-v2"{print $3; exit}')
    v1=$(printf '%s\n' "$info" | awk '$2=="github.com/aws/aws-sdk-go"{print $3; exit}')
    [ -z "$core$v1" ] && continue
    found=1; echo -e "$t\t${f#"$d"}\tv2core=${core:--}\tv1=${v1:--}" >> "$TMP_OUT"
  done < <(fd -H -I -t f -S +2m . "$d" 2>/dev/null)
  [ $found = 0 ] && echo -e "$t\t-\tno Go binary with the AWS SDK" >> "$TMP_OUT"
  chmod -R u+w "$d" 2>/dev/null; rm -rf "$d"
done

# Replace rows for the scanned tags, keep the rest.
pattern=$(printf '%s\n' $TAGS | sed 's/.*/^&\t/' )
{ [ -f "$OUT" ] && command grep -v -f <(printf '%s\n' "$pattern") "$OUT"; cat "$TMP_OUT"; } | sort -u > "$OUT.new"
mv "$OUT.new" "$OUT"; rm -f "$TMP_OUT"
echo "wrote $OUT"
"$HERE/fetch-partitions.sh" "$OUT"
