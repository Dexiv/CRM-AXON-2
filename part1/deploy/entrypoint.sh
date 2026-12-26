#!/bin/sh
# One image, explicit roles. Credentials are validated per role; no values are printed.
set -eu

fail() { echo "startup refused: $*" >&2; exit 64; }

need() {
    for name in "$@"; do
        eval "value=\${$name:-}"
        [ -n "$value" ] || fail "$name is not set"
    done
}

as_owner() {
    need AXON_OWNER_USER AXON_OWNER_PASSWORD
    AXON_USER="$AXON_OWNER_USER" AXON_PASSWORD="$AXON_OWNER_PASSWORD" "$@"
}

check_runtime_role() {
    python -c "import os, ops; ops.check_runtime(dict(os.environ))" \
        || fail "database runtime role would bypass row level security"
}

check_worker_org() {
    need AXON_WORKER_ORG
    python -c "import os,re,sys; sys.exit(0 if re.fullmatch(r'[A-Za-z0-9_-]{1,100}',os.environ['AXON_WORKER_ORG']) else 1)" \
        || fail "AXON_WORKER_ORG must be an organization slug"
}

check_channel_id() {
    need AXON_WORKER_CHANNEL
    python -c "import os,re,sys; sys.exit(0 if re.fullmatch(r'[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}',os.environ['AXON_WORKER_CHANNEL']) else 1)" \
        || fail "AXON_WORKER_CHANNEL must be a canonical channel UUID"
}

channel_secret() {
    # The UUID has been checked and the suffix is a static caller argument.
    hex=$(printf '%s' "$AXON_WORKER_CHANNEL" | tr -d '-' | tr 'abcdef' 'ABCDEF')
    eval "printf '%s' \"\${AXON_CHANNEL_${hex}_$1:-}\""
}

worker_loop() {
    interval="${AXON_WORKER_INTERVAL:-1}"
    case "$interval" in ''|*[!0-9]*) fail "AXON_WORKER_INTERVAL must be an integer 1–60";; esac
    [ "$interval" -ge 1 ] && [ "$interval" -le 60 ] || fail "AXON_WORKER_INTERVAL must be 1–60"
    failures=0
    child=""
    stop_worker() {
        if [ -n "$child" ]; then
            kill -TERM "$child" 2>/dev/null || :
            wait "$child" 2>/dev/null || :
        fi
        exit 0
    }
    trap stop_worker TERM INT
    while true; do
        "$@" & child=$!
        if wait "$child"; then
            failures=0
            pause="$interval"
        else
            failures=$((failures + 1))
            [ "$failures" -lt 5 ] || fail "worker failed five consecutive bounded batches; supervisor will restart it"
            pause=5
        fi
        child=""
        sleep "$pause" & child=$!
        wait "$child" || :
        child=""
    done
}

need AXON_SECRET_KEY AXON_HOSTS AXON_DB AXON_HOST AXON_USER AXON_PASSWORD
[ "$AXON_USER" != "${AXON_OWNER_USER:-}" ] || fail "AXON_USER must be the runtime role, not the table owner"

role="${1:-web}"
case "$role" in
    migrate)
        as_owner python manage.py migrate --noinput
        python /app/part1/deploy/provision_runtime.py
        ;;
    bootstrap)
        need BOOTSTRAP_ORG_SLUG BOOTSTRAP_ORG_NAME BOOTSTRAP_ADMIN BOOTSTRAP_ADMIN_PASSWORD
        as_owner python /app/part1/deploy/bootstrap_org.py
        ;;
    team)
        need AXON_OWNER_USER AXON_OWNER_PASSWORD
        shift
        exec python /app/part1/team_admin.py "$@"
        ;;
    web)
        check_runtime_role
        # Path without query string: search text stays out of access logs.
        exec gunicorn axon.wsgi:application --bind 0.0.0.0:8000 \
            --workers "${AXON_WEB_WORKERS:-3}" --timeout 30 \
            --access-logfile - --access-logformat '%(h)s %(t)s "%(m)s %(U)s" %(s)s %(B)s %(L)s'
        ;;
    channel-worker)
        check_worker_org
        check_channel_id
        check_runtime_role
        [ -n "$(channel_secret SECRET)" ] || fail "AXON_CHANNEL_<id>_SECRET is not set"
        worker_loop python manage.py channel_worker "$AXON_WORKER_ORG" "$AXON_WORKER_CHANNEL"
        ;;
    delivery-worker)
        check_worker_org
        check_channel_id
        check_runtime_role
        [ -n "$(channel_secret TOKEN)" ] || fail "AXON_CHANNEL_<id>_TOKEN is not set"
        [ "$(channel_secret ALLOW_SEND)" = "1" ] || fail "AXON_CHANNEL_<id>_ALLOW_SEND=1 is required for delivery"
        worker_loop python manage.py channel_worker "$AXON_WORKER_ORG" "$AXON_WORKER_CHANNEL" --send
        ;;
    recovery)
        check_worker_org
        check_runtime_role
        worker_loop python manage.py recover_pending "$AXON_WORKER_ORG"
        ;;
    *)
        exec "$@"
        ;;
esac
