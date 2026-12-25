#!/bin/sh
# One image, several roles. Each role checks its own mandatory secrets before it starts.
#   migrate          migrations as the table owner, then the runtime role, grants and the RLS report
#   bootstrap        first organization and administrator (owner role, run once)
#   team             change the team of an organization: part1/team_admin.py under the owner role
#   web              gunicorn under axon_runtime
#   channel-worker   incoming events of one channel, one bounded batch per tick
#   delivery-worker  the same plus outbound delivery (--send)
#   recovery         overdue interpretations of one organization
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
    # part1/ops.py refuses a superuser, a BYPASSRLS role or the owner of the axon tables.
    python -c "import os, ops; ops.check_runtime(dict(os.environ))" \
        || fail "database role $AXON_USER would bypass row level security"
}

channel_secret() {
    hex=$(printf '%s' "$AXON_WORKER_CHANNEL" | tr -d '-' | tr 'abcdef' 'ABCDEF')
    eval "printf '%s' \"\${AXON_CHANNEL_${hex}_$1:-}\""
}

worker_loop() {
    interval="${AXON_WORKER_INTERVAL:-1}"
    while true; do
        "$@" || sleep 5
        sleep "$interval"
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
        # The web role may only read memberships; the last-administrator rule is checked under a lock.
        need AXON_OWNER_USER AXON_OWNER_PASSWORD
        shift
        exec python /app/part1/team_admin.py "$@"
        ;;
    web)
        check_runtime_role
        # %(U)s is the path without the query string: search text (q) stays out of the log.
        exec gunicorn axon.wsgi:application --bind 0.0.0.0:8000 \
            --workers "${AXON_WEB_WORKERS:-3}" --timeout 30 \
            --access-logfile - --access-logformat '%(h)s %(t)s "%(m)s %(U)s" %(s)s %(B)s %(L)s'
        ;;
    channel-worker)
        need AXON_WORKER_ORG AXON_WORKER_CHANNEL
        check_runtime_role
        [ -n "$(channel_secret SECRET)" ] || fail "AXON_CHANNEL_<id>_SECRET is not set for $AXON_WORKER_CHANNEL"
        worker_loop python manage.py channel_worker "$AXON_WORKER_ORG" "$AXON_WORKER_CHANNEL"
        ;;
    delivery-worker)
        need AXON_WORKER_ORG AXON_WORKER_CHANNEL
        check_runtime_role
        [ -n "$(channel_secret TOKEN)" ] || fail "AXON_CHANNEL_<id>_TOKEN is not set for $AXON_WORKER_CHANNEL"
        [ "$(channel_secret ALLOW_SEND)" = "1" ] || fail "AXON_CHANNEL_<id>_ALLOW_SEND=1 is required for delivery"
        worker_loop python manage.py channel_worker "$AXON_WORKER_ORG" "$AXON_WORKER_CHANNEL" --send
        ;;
    recovery)
        need AXON_WORKER_ORG
        check_runtime_role
        worker_loop python manage.py recover_pending "$AXON_WORKER_ORG"
        ;;
    *)
        exec "$@"
        ;;
esac
