#!/bin/bash
# macOS-compatible resumed OCI blob pull (no python dependency): fetch the single layer of a ghcr tag
# with HTTP Range, appending across resets. The repo's .github/pull-artifact.sh uses GNU `stat -c`
# (macOS lacks it); this uses `stat -f%z` and sed/awk for JSON, so it runs on the macOS runner.
set -u
reg=${1:?registry}; repo=${2:?repo}; tag=${3:?tag}; dest=${4:?dest}; attempts=${5:-40}

get_json_str(){ sed -n "s/.*\"$1\":\"\([^\"]*\)\".*/\1/p" | head -1; }

token=$(curl -fsSL "https://${reg}/token?scope=repository:${repo}:pull" | get_json_str token)
[ -n "$token" ] || { echo "no token" >&2; exit 1; }
auth="Authorization: Bearer ${token}"
acc='application/vnd.oci.image.manifest.v1+json,application/vnd.oci.image.index.v1+json,application/vnd.docker.distribution.manifest.v2+json'

man=$(curl -fsSL -H "$auth" -H "Accept: $acc" "https://${reg}/v2/${repo}/manifests/${tag}")

# THE FIRST "digest" IN AN OCI MANIFEST IS THE CONFIG, NOT THE LAYER. Take the layer digest out of
# the "layers":[ ... ] array specifically (there is one layer here - the tar holding disk.raw).
layer_digest() {
  # $1 = manifest json on stdin; print the first layers[].digest
  tr ',' '\n' | awk '/"layers"[[:space:]]*:[[:space:]]*\[/{inl=1}
                     inl && /"digest"[[:space:]]*:[[:space:]]*"sha256:/{
                       match($0,/"sha256:[0-9a-f]+"/); print substr($0,RSTART+1,RLENGTH-2); exit }'
}
if printf '%s' "$man" | grep -q '"mediaType":"application/vnd.oci.image.index'; then
  idxdigest=$(printf '%s' "$man" | grep -o '"digest":"sha256:[^"]*"' | head -1 | sed 's/.*"\(sha256:[^"]*\)"/\1/')
  sub=$(curl -fsSL -H "$auth" -H "Accept: $acc" "https://${reg}/v2/${repo}/manifests/${idxdigest}")
  ldigest=$(printf '%s' "$sub" | layer_digest)
else
  ldigest=$(printf '%s' "$man" | layer_digest)
fi
echo "layer=$ldigest"

url="https://${reg}/v2/${repo}/blobs/${ldigest}"
total=$(curl -fsSIL -H "$auth" "$url" | awk 'tolower($1)=="content-length:"{gsub("\r","");print $2}' | tail -1)
echo "total=$total"
[ -n "$total" ] && [ "$total" -gt 0 ] || { echo "no content-length" >&2; exit 1; }

part="${dest}.part"
size_of(){ [ -f "$1" ] && /usr/bin/stat -f%z "$1" || echo 0; }
i=0
while [ "$i" -lt "$attempts" ]; do
  i=$((i+1))
  have=$(size_of "$part")
  [ "$have" -ge "$total" ] && break
  echo "attempt $i: have $have / $total"
  curl -fL --retry 2 --retry-delay 5 -H "$auth" -H "Range: bytes=${have}-" "$url" \
       -o "${part}.chunk" 2>/dev/null || true
  [ -s "${part}.chunk" ] && cat "${part}.chunk" >> "$part"
  rm -f "${part}.chunk"
  sleep 3
done
have=$(size_of "$part")
[ "$have" -ge "$total" ] || { echo "gave up: $have/$total" >&2; exit 1; }
mv "$part" "$dest"
echo "done $dest ($(size_of "$dest"))"
