#!/bin/bash
# macOS-compatible resumed OCI blob pull: fetch the single layer of a ghcr tag with HTTP Range,
# appending across resets. The repo's .github/pull-artifact.sh does this for Linux but uses `stat -c`
# (GNU), which macOS lacks; this is the same idea with `stat -f%z` and bash.
#
#   macpull.sh <registry> <repository> <tag> <dest> [attempts]
set -u
reg=${1:?registry}; repo=${2:?repo}; tag=${3:?tag}; dest=${4:?dest}; attempts=${5:-20}
token=$(curl -fsS "https://${reg}/token?scope=repository:${repo}:pull" | /usr/bin/python3 -c 'import json,sys;print(json.load(sys.stdin)["token"])')
auth="Authorization: Bearer ${token}"
acc='application/vnd.oci.image.manifest.v1+json,application/vnd.oci.image.index.v1+json,application/vnd.docker.distribution.manifest.v2+json'
man=$(curl -fsS -H "$auth" -H "Accept: $acc" "https://${reg}/v2/${repo}/manifests/${tag}")
# if it is an index, take the first manifest digest
digest=$(printf '%s' "$man" | /usr/bin/python3 -c '
import json,sys
d=json.load(sys.stdin)
if "layers" in d:
    print(d["layers"][0]["digest"])
else:
    print(d["manifests"][0]["digest"])
')
echo "digest=$digest"
# if we got an index sub-manifest, resolve its layer digest
sub=$(curl -fsS -H "$auth" -H "Accept: $acc" "https://${reg}/v2/${repo}/manifests/${digest}")
ldigest=$(printf '%s' "$sub" | /usr/bin/python3 -c 'import json,sys;d=json.load(sys.stdin);print(d["layers"][0]["digest"])')
echo "layer=$ldigest"
part="${dest}.part"
size_of(){ [ -f "$1" ] && /usr/bin/stat -f%z "$1" || echo 0; }
i=0
while [ "$i" -lt "$attempts" ]; do
  i=$((i+1))
  total=$(curl -fsSI -H "$auth" "https://${reg}/v2/${repo}/blobs/${ldigest}" | awk 'tolower($1)=="content-length:"{gsub("\r","");print $2;exit}')
  total=${total:-0}
  have=$(size_of "$part")
  [ "$total" -gt 0 ] && [ "$have" -ge "$total" ] && { mv "$part" "$dest"; echo "done $dest ($(size_of "$dest"))"; exit 0; }
  echo "attempt $i: have $have / total $total"
  curl -fL --retry 2 --retry-delay 5 -H "$auth" -H "Range: bytes=${have}-" \
       "https://${reg}/v2/${repo}/blobs/${ldigest}" -o "${part}.chunk" 2>/dev/null || true
  # append the chunk (Range continues from `have`)
  [ -s "${part}.chunk" ] && cat "${part}.chunk" >> "$part"
  rm -f "${part}.chunk"
  have=$(size_of "$part")
  [ "$total" -gt 0 ] && [ "$have" -ge "$total" ] && { mv "$part" "$dest"; echo "done $dest ($have)"; exit 0; }
  sleep 3
done
echo "gave up after $attempts attempts; have $(size_of "$part")" >&2
exit 1
