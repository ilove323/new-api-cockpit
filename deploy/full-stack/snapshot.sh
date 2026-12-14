# Shared by the installed controller and one-time v0.5 migration tool.
snapshot() {
    local out=$1 db=$2 redis=$3 old_receipts=${4:-} paired=${5:-} d ref
    [[ -n $db && -n $redis ]] || fail "先启动 PostgreSQL 和 New API Redis。"
    echo "备份批次：$out"
    mkdir "$out"/{database,private}
    local admin=${POSTGRES_USER:-postgres}
    local -a dbs=("${SOURCE_DB:-new_api}") datafiles=(data/new-api) files=(docker-compose.yml) private=()
    if [[ -n $paired ]]; then
        # The original gateway binds ./data, while chat lives under the other root.
        datafiles=(data)
        private=(docker-compose.yml)
        for d in .env docker-compose.override.yml; do
            if [[ -f $d ]]; then private+=("$d"); fi
        done
        local -a cpfiles=(docker-compose.yml)
        for d in docker-compose.override.yml .env config chat-capabilities.json image-studio-capabilities.json; do
            if [[ -e $paired/$d ]]; then cpfiles+=("$d"); fi
        done
        tar -C "$paired" -czf "$out/private/old-cockpit.tar.gz" "${cpfiles[@]}"
        tar -C "$paired" -czf "$out/chat.tar.gz" data/chat
    elif [[ -n $old_receipts ]]; then
        files+=(install/postgres-init.sql)
        private+=(.env config)
    else
        files+=(ctl config/new-api.env config/nginx/nginx.conf)
        private+=(config/secrets.env)
        if [[ -d config/nginx/ssl ]]; then private+=(config/nginx/ssl); fi
        if [[ -f cockpit.yml ]]; then files+=(cockpit.yml config/cockpit.env); fi
    fi
    if [[ -n $old_receipts || -f cockpit.yml ]]; then
        dbs+=("${MONITOR_DB:-new_api_cockpit}")
        [[ -n $paired ]] || datafiles+=(data/chat)
    fi
    printf '%s\n' "${dbs[@]}" >"$out/databases"
    docker exec "$db" pg_dumpall -U "$admin" -l postgres --globals-only >"$out/private/roles.sql"
    for d in "${dbs[@]}"; do
        docker exec "$db" pg_dump -U "$admin" -Fc -C "$d" >"$out/database/$d.dump"
        docker exec -i "$db" pg_restore -l <"$out/database/$d.dump" >/dev/null
    done
    for ref in "$redis" "$old_receipts"; do
        [[ -n $ref ]] || continue
        if [[ $ref == "$redis" ]]; then d=redis; else d=receipts; fi
        docker exec "$ref" sh -ec 'umask 077
            dump=$(mktemp /data/.cockpit-snapshot.XXXXXXXX)
            trap "rm -f -- $dump" EXIT
            redis-cli --rdb "$dump" >/dev/null
            redis-check-rdb "$dump" >/dev/null
            cat "$dump"' >"$out/$d.rdb"
    done
    tar -czf "$out/files.tar.gz" "${datafiles[@]}"
    if [[ -z $paired ]]; then tar -czf "$out/site.tar.gz" "${files[@]}"; fi
    tar -czf "$out/private/keys.tar.gz" "${private[@]}"
    docker exec "$db" psql -XAtU "$admin" -d postgres -c 'select system_identifier from pg_control_system()' >"$out/cluster"
    docker inspect -f '{{.Image}}' "$db" >"$out/postgres-image"
    for d in "$out"/*.tar.gz "$out"/private/*.tar.gz; do tar -tzf "$d" >/dev/null; done
    (cd "$out" || exit 1; sha256sum -- cluster databases postgres-image *.gz *.rdb database/*.dump private/* >.checks; sha256sum --check --quiet .checks; mv .checks SHA256SUMS)
    echo '快照已校验；跨库一致性恢复请使用停写备份。将 private 与数据分别加密托管。'
}
