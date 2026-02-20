#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CLI="${ROOT_DIR}/privacy-feed"

if [[ ! -x "${CLI}" ]]; then
  echo "Missing executable: ${CLI}"
  exit 1
fi

CRON_TMP="$(mktemp)"
crontab -l > "${CRON_TMP}" 2>/dev/null || true

INGEST_LINE="0 7 * * * cd ${ROOT_DIR} && ${CLI} run --all >> ${ROOT_DIR}/logs/cron.log 2>&1"
DIGEST_LINE="15 7 * * 1 cd ${ROOT_DIR} && ${CLI} export digest --period weekly --date $(date +\\%F) --out ${ROOT_DIR}/exports/weekly-$(date +\\%F).md >> ${ROOT_DIR}/logs/cron.log 2>&1"

mkdir -p "${ROOT_DIR}/logs" "${ROOT_DIR}/exports"

grep -v "privacy-feed run --all" "${CRON_TMP}" | grep -v "privacy-feed export digest" > "${CRON_TMP}.new" || true
{
  cat "${CRON_TMP}.new"
  echo "${INGEST_LINE}"
  echo "${DIGEST_LINE}"
} | crontab -

rm -f "${CRON_TMP}" "${CRON_TMP}.new"
echo "Installed cron jobs for privacy-feed."
