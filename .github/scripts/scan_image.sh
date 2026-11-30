#!/usr/bin/env bash
set -euo pipefail

image="$1"
reports="$2"
: "${TRIVY_IMAGE:?Set a pinned Trivy image}"
: "${RUNNER_TEMP:?Set a temporary working directory}"
: "${TARGET_PLATFORM:?Set the image platform}"

mkdir -p "$reports" "$RUNNER_TEMP/trivy-cache"
input_dir="$(mktemp -d "$RUNNER_TEMP/trivy-image.XXXXXX")"
trap 'rm -rf "$input_dir"' EXIT
docker image save --output "$input_dir/image.tar" "$image"
docker image inspect "$image" > "$reports/image.json"
git rev-parse HEAD > "$reports/COMMIT"
scanner=(docker run --rm --memory 1g --cpus 2 --pids-limit 128
    --volume "$input_dir:/images:ro"
    --volume "$reports:/reports"
    --volume "$RUNNER_TEMP/trivy-cache:/cache"
    "$TRIVY_IMAGE" --cache-dir /cache)

# use one fresh vulnerability database for the report, SBOM and release gate
"${scanner[@]}" image --download-db-only
cp "$RUNNER_TEMP/trivy-cache/db/metadata.json" "$reports/database.json"
options=(image --input /images/image.tar --platform "$TARGET_PLATFORM"
    --skip-db-update --offline-scan --scanners vuln --ignorefile /dev/null --timeout 10m)
"${scanner[@]}" "${options[@]}" --format json --output /reports/vulnerabilities.json
"${scanner[@]}" "${options[@]}" --format cyclonedx --output /reports/sbom.cdx.json
# keep all findings in the reports; block released fixes for High and Critical findings
"${scanner[@]}" "${options[@]}" --ignore-unfixed --severity HIGH,CRITICAL \
    --exit-code 1 --format table --output /reports/release-gate.txt
