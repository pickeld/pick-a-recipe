#!/usr/bin/env bash
# Deploy (or update) the Pick-a-Recipe stack on Portainer via REST API.
# Image: pickeld/pick-a-recipe:latest
#
# Usage:
#   # Credentials in portainer/stack.env.local (recommended):
#   ./scripts/portainer-deploy.sh --pull
#
#   # Or pass explicitly:
#   PORTAINER_URL=https://your-portainer:9443 \
#   PORTAINER_USER=admin \
#   PORTAINER_PASSWORD=secret \
#   ./scripts/portainer-deploy.sh --pull
#   ./scripts/portainer-deploy.sh --dev --force-recreate   # bind-mount source + hot reload
#
# Options:
#   --dev             Use portainer/stack.dev.yml (source bind-mount + FLASK_DEBUG)
#   --pull            Pull latest image when updating
#   --force-recreate  Delete existing stack (incl. external) and recreate via Portainer
#   --stop-external   Stop containers deployed outside Portainer before deploying
#                     (migration cleanup; off by default so routine updates never
#                     kill the live container outside Portainer's control)
#   --if-exists       Only update: when the stack does not exist, skip and exit 0
#   --keep-env        Keep the stack's env in Portainer instead of sending
#                     stack.env(.local). Needs --endpoint-id and only touches a
#                     stack with that name on that endpoint; an inactive stack is
#                     skipped, and nothing is ever created or deleted
#   --dry-run         Print config and exit
#   --help            Show help

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${REPO_ROOT}"

# Bundled jq fallback
if ! command -v jq &>/dev/null; then
  JQ_BIN="${SCRIPT_DIR}/jq"
  if [[ ! -x "${JQ_BIN}" ]]; then
    echo "[portainer] Downloading jq..."
    curl -fsSL -o "${JQ_BIN}" https://github.com/jqlang/jq/releases/download/jq-1.7.1/jq-linux-amd64
    chmod +x "${JQ_BIN}"
  fi
  export PATH="${SCRIPT_DIR}:${PATH}"
fi

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
CYAN='\033[0;36m'
RESET='\033[0m'

info()    { echo -e "${CYAN}[portainer]${RESET} $*"; }
success() { echo -e "${GREEN}[portainer]${RESET} $*"; }
warn()    { echo -e "${YELLOW}[portainer]${RESET} $*"; }
error()   { echo -e "${RED}[portainer] ERROR:${RESET} $*" >&2; }
die()     { error "$*"; exit 1; }

PORTAINER_URL="${PORTAINER_URL:-}"
PORTAINER_USER="${PORTAINER_USER:-}"
PORTAINER_PASSWORD="${PORTAINER_PASSWORD:-}"
PORTAINER_API_KEY="${PORTAINER_API_KEY:-}"
PORTAINER_TLS_HOST="${PORTAINER_TLS_HOST:-}"
PORTAINER_ENDPOINT_ID="${PORTAINER_ENDPOINT_ID:-}"
STACK_NAME="${STACK_NAME:-pick-a-recipe}"
COMPOSE_FILE="${COMPOSE_FILE:-portainer/stack.yml}"
PULL_IMAGE=false
FORCE_RECREATE=false
STOP_EXTERNAL=false
IF_EXISTS=false
KEEP_ENV=false
DRY_RUN=false
DEV_MODE=false

if [[ -f "portainer/stack.env.local" ]]; then
  ENV_FILE="portainer/stack.env.local"
elif [[ -f "portainer/stack.env" ]]; then
  ENV_FILE="portainer/stack.env"
else
  ENV_FILE=""
fi

while [[ $# -gt 0 ]]; do
  case "$1" in
    --url)          PORTAINER_URL="$2"; shift 2 ;;
    --user)         PORTAINER_USER="$2"; shift 2 ;;
    --password)     PORTAINER_PASSWORD="$2"; shift 2 ;;
    --api-key)      PORTAINER_API_KEY="$2"; shift 2 ;;
    --tls-host)     PORTAINER_TLS_HOST="$2"; shift 2 ;;
    --endpoint-id)  PORTAINER_ENDPOINT_ID="$2"; shift 2 ;;
    --stack-name)   STACK_NAME="$2"; shift 2 ;;
    --env-file)     ENV_FILE="$2"; shift 2 ;;
    --compose)      COMPOSE_FILE="$2"; shift 2 ;;
    --pull)         PULL_IMAGE=true; shift ;;
    --dev)          DEV_MODE=true; COMPOSE_FILE="portainer/stack.dev.yml"; shift ;;
    --force-recreate) FORCE_RECREATE=true; shift ;;
    --stop-external)  STOP_EXTERNAL=true; shift ;;
    --if-exists)    IF_EXISTS=true; shift ;;
    --keep-env)     KEEP_ENV=true; shift ;;
    --dry-run)      DRY_RUN=true; shift ;;
    --help|-h)
      sed -n '2,26p' "$0" | sed 's/^# \?//'
      exit 0
      ;;
    *) warn "Unknown argument: $1"; shift ;;
  esac
done

# Load credentials from stack.env.local when not passed on CLI
if [[ -n "${ENV_FILE}" && -f "${ENV_FILE}" ]]; then
  while IFS= read -r line || [[ -n "${line}" ]]; do
    [[ -z "${line}" || "${line}" =~ ^[[:space:]]*# ]] && continue
    [[ "${line}" != *"="* ]] && continue
    key="${line%%=*}"
    value="${line#*=}"
    value="${value%%#*}"
    value="${value%"${value##*[![:space:]]}"}"
    case "${key}" in
      PORTAINER_URL)     [[ -z "${PORTAINER_URL}" ]] && PORTAINER_URL="${value}" ;;
      PORTAINER_USER)    [[ -z "${PORTAINER_USER}" ]] && PORTAINER_USER="${value}" ;;
      PORTAINER_PASSWORD) [[ -z "${PORTAINER_PASSWORD}" ]] && PORTAINER_PASSWORD="${value}" ;;
      PORTAINER_API_KEY) [[ -z "${PORTAINER_API_KEY}" ]] && PORTAINER_API_KEY="${value}" ;;
      PORTAINER_TLS_HOST) [[ -z "${PORTAINER_TLS_HOST}" ]] && PORTAINER_TLS_HOST="${value}" ;;
      PORTAINER_ENDPOINT_ID) [[ -z "${PORTAINER_ENDPOINT_ID}" ]] && PORTAINER_ENDPOINT_ID="${value}" ;;
    esac
  done < "${ENV_FILE}"
fi

command -v curl &>/dev/null || die "curl is required."
command -v jq   &>/dev/null || die "jq is required."
[[ -f "${COMPOSE_FILE}" ]] || die "Compose file not found: ${COMPOSE_FILE}"
[[ -n "${PORTAINER_URL}" ]] || die "PORTAINER_URL is required (set in portainer/stack.env.local)."
if [[ -z "${PORTAINER_API_KEY}" ]]; then
  [[ -n "${PORTAINER_USER}" ]] || die "PORTAINER_USER is required (or set PORTAINER_API_KEY)."
  [[ -n "${PORTAINER_PASSWORD}" ]] || die "PORTAINER_PASSWORD is required (or set PORTAINER_API_KEY)."
fi

PORTAINER_URL="${PORTAINER_URL%/}"
PORTAINER_AUTH_MODE="jwt"
[[ -n "${PORTAINER_API_KEY}" ]] && PORTAINER_AUTH_MODE="apikey"
ENDPOINT_GIVEN=false
[[ -n "${PORTAINER_ENDPOINT_ID}" ]] && ENDPOINT_GIVEN=true

# Credentials, env values and request bodies reach curl and jq only through
# files in this directory, never through their arguments, which any local user
# can read in the process list.
umask 077
WORK_DIR="$(mktemp -d)"
trap 'rm -rf "${WORK_DIR}"' EXIT
RESPONSE="${WORK_DIR}/response"
ENV_FILE_JSON="${WORK_DIR}/env.json"
PAYLOAD="${WORK_DIR}/payload.json"

build_env_json() {
  # Merge portainer/stack.env (defaults) + stack.env.local (overrides).
  # Portainer only receives vars listed here — compose ${VAR} refs need matching stack env entries.
  local base_file="${REPO_ROOT}/portainer/stack.env"
  local override_file="${ENV_FILE:-}"
  python3 - "${base_file}" "${override_file}" <<'PY'
import json, sys

def load_env(path: str) -> dict[str, str]:
    out: dict[str, str] = {}
    if not path:
        return out
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                key = key.strip()
                if key.startswith("PORTAINER_"):
                    continue
                out[key] = value.strip()
    except FileNotFoundError:
        pass
    return out

merged = load_env(sys.argv[1])
merged.update(load_env(sys.argv[2]))
print(json.dumps([{"name": k, "value": v} for k, v in merged.items()]))
PY
}

echo "[]" > "${ENV_FILE_JSON}"
if [[ "${KEEP_ENV}" != "true" && ( -f "${REPO_ROOT}/portainer/stack.env" || ( -n "${ENV_FILE}" && -f "${ENV_FILE}" ) ) ]]; then
  build_env_json > "${ENV_FILE_JSON}"
fi

stop_external_containers() {
  info "Stopping containers deployed outside Portainer..."
  docker compose -f "${REPO_ROOT}/docker-compose.srv2.yml" -p social_recipes down 2>/dev/null || true
  docker compose -f "${COMPOSE_FILE}" -p "${STACK_NAME}" down 2>/dev/null || true
  docker compose -f "/data/compose/521/docker-compose.yml" -p "${STACK_NAME}" down 2>/dev/null || true
  docker rm -f social-recipes pick-a-recipe 2>/dev/null || true
}

URL_HOST="$(python3 -c 'import sys; from urllib.parse import urlparse; print(urlparse(sys.argv[1]).hostname or "")' "${PORTAINER_URL}")"
URL_PORT="$(python3 -c 'import sys; from urllib.parse import urlparse; p=urlparse(sys.argv[1]); print(p.port or (443 if p.scheme=="https" else 80))' "${PORTAINER_URL}")"

write_headers() {
  {
    echo "Content-Type: application/json"
    if [[ "${PORTAINER_AUTH_MODE}" == "apikey" ]]; then
      printf 'X-API-Key: %s\n' "${PORTAINER_API_KEY}"
    elif [[ -n "${PORTAINER_TOKEN:-}" ]]; then
      printf 'Authorization: Bearer %s\n' "${PORTAINER_TOKEN}"
    fi
  } > "${WORK_DIR}/headers"
}

# portainer_api METHOD PATH [BODY_FILE]
# Leaves the response body in ${RESPONSE} and the HTTP status (000 when there
# was no answer in time) in ${WORK_DIR}/status. Prints nothing.
portainer_api() {
  local method="$1" path="$2" body="${3:-}" max_time=60 status
  [[ "${method}" == "GET" ]] || max_time=300
  local args=(-sk --connect-timeout 10 --max-time "${max_time}" -X "${method}"
    -H "@${WORK_DIR}/headers" -o "${RESPONSE}" -w '%{http_code}' "${PORTAINER_URL}/api${path}")
  if [[ -n "${PORTAINER_TLS_HOST}" && -n "${URL_HOST}" ]]; then
    args+=(--resolve "${PORTAINER_TLS_HOST}:${URL_PORT}:${URL_HOST}")
  fi
  [[ -n "${body}" ]] && args+=(--data-binary "@${body}")
  rm -f "${RESPONSE}"
  status="$(curl "${args[@]}")" || status="000"
  echo "${status}" > "${WORK_DIR}/status"
  [[ -f "${RESPONSE}" ]] || : > "${RESPONSE}"
}

# Error messages are fixed text and the HTTP status. Portainer's own error text
# is never printed: a Compose error can quote the env line it failed on.
require_ok() {
  local what="$1" status
  status="$(cat "${WORK_DIR}/status")"
  [[ "${status}" == 2?? ]] && return 0
  case "${status}" in
    000) die "No answer from Portainer for the ${what} in time. Check PORTAINER_URL${PORTAINER_TLS_HOST:+ and PORTAINER_TLS_HOST}." ;;
    401|403) die "Portainer refused the ${what} (HTTP ${status}). If the API key is no longer accepted, reissue it in Portainer under My account > Access tokens, then update the PORTAINER_API_KEY secret." ;;
    *) die "Portainer answered the ${what} with HTTP ${status}." ;;
  esac
}

require_json_array() {
  require_ok "$1"
  jq -e 'type == "array"' "${RESPONSE}" &>/dev/null \
    || die "Expected a JSON array for the $1. Check that PORTAINER_URL points at the Portainer API and not a proxy error page."
}

notice() {
  warn "$*"
  [[ -n "${GITHUB_ACTIONS:-}" ]] && echo "::notice::$*"
  return 0
}

info "Portainer URL : ${PORTAINER_URL}"
info "Stack name    : ${STACK_NAME}"
info "Compose file  : ${COMPOSE_FILE}"
info "Dev mode      : ${DEV_MODE}"
info "Pull image    : ${PULL_IMAGE}"
info "Force recreate: ${FORCE_RECREATE}"
info "Stop external : ${STOP_EXTERNAL}"
info "If exists     : ${IF_EXISTS}"
info "Keep env      : ${KEEP_ENV}"
if [[ "${KEEP_ENV}" == "true" ]]; then
  [[ "${FORCE_RECREATE}" == "true" ]] && die "--keep-env and --force-recreate cannot be combined."
  [[ "${ENDPOINT_GIVEN}" == "true" ]] || die "--keep-env needs --endpoint-id (or PORTAINER_ENDPOINT_ID)."
fi
[[ "${DRY_RUN}" == "true" ]] && { success "Dry run — exiting."; exit 0; }

if [[ "${STOP_EXTERNAL}" == "true" ]]; then
  stop_external_containers
fi

write_headers
if [[ "${PORTAINER_AUTH_MODE}" == "apikey" ]]; then
  # /status has a public access policy, so a 200 here says nothing about the
  # API key — it only proves the URL and TLS path are good. Key validity is
  # established by the first authenticated call, /endpoints below.
  info "Checking the Portainer API is reachable..."
  portainer_api GET "/status"
  require_ok "status request"
  jq -e '.Version' "${RESPONSE}" &>/dev/null \
    || die "Cannot reach the Portainer API. Check PORTAINER_URL${PORTAINER_TLS_HOST:+ and PORTAINER_TLS_HOST}."
else
  info "Authenticating..."
  PORTAINER_USER="${PORTAINER_USER}" PORTAINER_PASSWORD="${PORTAINER_PASSWORD}" \
    jq -n '{username: env.PORTAINER_USER, password: env.PORTAINER_PASSWORD}' > "${WORK_DIR}/auth.json"
  portainer_api POST "/auth" "${WORK_DIR}/auth.json"
  rm -f "${WORK_DIR}/auth.json"
  PORTAINER_TOKEN="$(jq -r '.jwt // empty' "${RESPONSE}" 2>/dev/null || true)"
  [[ -n "${PORTAINER_TOKEN}" ]] || die "Authentication failed (HTTP $(cat "${WORK_DIR}/status")). Check PORTAINER_URL/USER/PASSWORD."
  write_headers
fi

if [[ -z "${PORTAINER_ENDPOINT_ID}" ]]; then
  portainer_api GET "/endpoints"
  require_json_array "environment list"
  PORTAINER_ENDPOINT_ID="$(jq -r '.[] | select(.Name=="srv2" or .Name=="local") | .Id' "${RESPONSE}" | head -1)"
  if [[ -z "${PORTAINER_ENDPOINT_ID}" ]]; then
    PORTAINER_ENDPOINT_ID="$(jq -r '.[0].Id // empty' "${RESPONSE}")"
  fi
  [[ -n "${PORTAINER_ENDPOINT_ID}" ]] || die "No Portainer endpoints found."
  endpoint_name="$(jq -r --arg id "${PORTAINER_ENDPOINT_ID}" '.[] | select(.Id==($id|tonumber)) | .Name' "${RESPONSE}")"
  info "Using endpoint: ${endpoint_name:-unknown} (ID ${PORTAINER_ENDPOINT_ID})"
fi
[[ "${PORTAINER_ENDPOINT_ID}" =~ ^[0-9]+$ ]] || die "The endpoint ID must be a number."

portainer_api GET "/stacks"
require_json_array "stack list"
cp "${RESPONSE}" "${WORK_DIR}/stacks.json"
# shellcheck disable=SC2016 # $name and $ep are jq variables
if [[ "${KEEP_ENV}" == "true" ]]; then
  # Name and endpoint must both match: a same-name stack elsewhere is not ours.
  matches="$(jq -r --arg name "${STACK_NAME}" --argjson ep "${PORTAINER_ENDPOINT_ID}" \
    '[.[] | select(.Name == $name and .EndpointId == $ep)] | length' "${WORK_DIR}/stacks.json")"
  [[ "${matches}" -le 1 ]] || die "More than one stack '${STACK_NAME}' on endpoint ${PORTAINER_ENDPOINT_ID}; not touching any."
  select_stack='.[] | select(.Name == $name and .EndpointId == $ep)'
else
  select_stack='.[] | select(.Name == $name)'
fi
existing_id="$(jq -r --arg name "${STACK_NAME}" --argjson ep "${PORTAINER_ENDPOINT_ID}" \
  "${select_stack} | .Id" "${WORK_DIR}/stacks.json" | head -1)"
existing_status="$(jq -r --arg name "${STACK_NAME}" --argjson ep "${PORTAINER_ENDPOINT_ID}" \
  "${select_stack} | .Status" "${WORK_DIR}/stacks.json" | head -1)"

if [[ -z "${existing_id}" && "${KEEP_ENV}" == "true" ]]; then
  elsewhere="$(jq -r --arg name "${STACK_NAME}" '[.[] | select(.Name == $name) | .EndpointId | tostring] | join(", ")' \
    "${WORK_DIR}/stacks.json")"
  [[ -n "${elsewhere}" ]] && notice "Stack '${STACK_NAME}' exists only on endpoint(s) ${elsewhere}, not ${PORTAINER_ENDPOINT_ID}; leaving it alone."
  [[ "${IF_EXISTS}" == "true" ]] || die "--keep-env needs an existing stack; '${STACK_NAME}' is not on endpoint ${PORTAINER_ENDPOINT_ID}."
fi

if [[ -z "${existing_id}" && "${IF_EXISTS}" == "true" ]]; then
  notice "Stack '${STACK_NAME}' does not exist on endpoint ${PORTAINER_ENDPOINT_ID}; skipping (--if-exists)."
  exit 0
fi

if [[ "${KEEP_ENV}" == "true" && "${existing_status}" != "1" ]]; then
  notice "Stack '${STACK_NAME}' (ID ${existing_id}) is not active (status ${existing_status}); skipping. Start it in Portainer, then redeploy."
  exit 0
fi

if [[ "${KEEP_ENV}" != "true" && -n "${existing_id}" && ( "${FORCE_RECREATE}" == "true" || "${existing_status}" == "2" ) ]]; then
  warn "Removing existing stack '${STACK_NAME}' (ID ${existing_id}, status ${existing_status})..."
  portainer_api DELETE "/stacks/${existing_id}?endpointId=${PORTAINER_ENDPOINT_ID}"
  [[ "$(cat "${WORK_DIR}/status")" == 2?? ]] || warn "Delete answered HTTP $(cat "${WORK_DIR}/status")"
  existing_id=""
fi

if [[ -z "${existing_id}" ]]; then
  info "Creating stack '${STACK_NAME}' via Portainer..."
  jq --arg name "${STACK_NAME}" --rawfile compose "${COMPOSE_FILE}" \
    '{name: $name, stackFileContent: $compose, env: .}' "${ENV_FILE_JSON}" > "${PAYLOAD}"
  portainer_api POST "/stacks/create/standalone/string?endpointId=${PORTAINER_ENDPOINT_ID}" "${PAYLOAD}"
  require_ok "stack create"
else
  if [[ "${KEEP_ENV}" == "true" ]]; then
    # Read the env as late as possible, right before writing it back, so a
    # change made in Portainer meanwhile (a key rotation) is not undone.
    portainer_api GET "/stacks/${existing_id}"
    require_ok "stack read"
    jq -e '.Env // [] | if type == "array" then . else error end' "${RESPONSE}" > "${ENV_FILE_JSON}" 2>/dev/null \
      || die "Could not read the env of stack '${STACK_NAME}' (ID ${existing_id})."
    info "Keeping the stack env: $(jq -r 'map(.name) | join(", ")' "${ENV_FILE_JSON}")"
  fi
  info "Updating stack '${STACK_NAME}' (ID ${existing_id})..."
  jq --rawfile compose "${COMPOSE_FILE}" --argjson pull "${PULL_IMAGE}" \
    '{stackFileContent: $compose, env: ., pullImage: $pull, prune: false}' "${ENV_FILE_JSON}" > "${PAYLOAD}"
  portainer_api PUT "/stacks/${existing_id}?endpointId=${PORTAINER_ENDPOINT_ID}" "${PAYLOAD}"
  require_ok "stack update"
fi
rm -f "${PAYLOAD}"

stack_id="$(jq -r '.Id // empty' "${RESPONSE}" 2>/dev/null || true)"
[[ -n "${stack_id}" ]] || die "Portainer accepted the deploy but returned no stack ID."

success "Stack '${STACK_NAME}' deployed under Portainer control (ID: ${stack_id})"
if [[ "${DEV_MODE}" == "true" ]]; then
  info "Dev mode: /opt/pick-a-recipe is bind-mounted — edit files locally, refresh browser (Python auto-reloads)"
fi
[[ "${STACK_NAME}" == "pick-a-recipe" ]] && info "App URL: http://192.168.127.252:5006"
exit 0
