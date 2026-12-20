_codex_auth_restart_app_server() {
    local prefix="${1:-auth 已切换}"
    if ! command -v pkill >/dev/null 2>&1; then
        print -u2 -- "${prefix}，但找不到 pkill；请手动重启 Codex app-server。"
        return 1
    fi

    # The Codex client owns its app-server child and starts it again when needed.
    pkill -u "$EUID" -f '(^|/)codex app-server([[:space:]]|$)' 2>/dev/null
    local result=$?
    if (( result > 1 )); then
        print -u2 -- "${prefix}，但停止 app-server 失败；请手动重启 Codex。"
        return 1
    fi
}

_mycodex_extract_auth_owner() {
    emulate -L zsh

    local auth_file="$1"
    local content id_token payload_b64 payload_json user_id='' account_id=''
    local -a jwt_parts match mbegin mend

    reply=()
    if [[ ! -f "$auth_file" || ! -r "$auth_file" ]]; then
        print -u2 -- "默认授权文件不存在或不可读: $auth_file"
        return 1
    fi
    if ! command -v base64 >/dev/null 2>&1; then
        print -u2 -- '找不到 base64，无法解析当前默认账户标识。'
        return 1
    fi

    content="$(<"$auth_file")" || return 1
    if [[ "$content" =~ '"account_id"[[:space:]]*:[[:space:]]*"([^"]+)"' ]]; then
        account_id="$match[1]"
    fi
    if [[ ! "$content" =~ '"id_token"[[:space:]]*:[[:space:]]*"([^"]+)"' ]]; then
        print -u2 -- "当前默认授权不含 ChatGPT 账户标识（仅支持 ChatGPT 登录账户）: $auth_file"
        return 1
    fi
    id_token="$match[1]"

    jwt_parts=("${(@s:.:)id_token}")
    if (( ${#jwt_parts} != 3 )) || [[ -z "${jwt_parts[2]}" ]]; then
        print -u2 -- "当前默认授权的 id_token 格式异常: $auth_file"
        return 1
    fi

    payload_b64="${jwt_parts[2]//-/+}"
    payload_b64="${payload_b64//_/\/}"
    case $(( ${#payload_b64} % 4 )) in
        0) ;;
        2) payload_b64+='==' ;;
        3) payload_b64+='=' ;;
        *)
            print -u2 -- "当前默认授权的 id_token 负载长度异常: $auth_file"
            return 1
            ;;
    esac

    if ! payload_json="$(print -rn -- "$payload_b64" | base64 -d 2>/dev/null)"; then
        print -u2 -- "解码当前默认授权的 id_token 失败: $auth_file"
        return 1
    fi

    if [[ "$payload_json" =~ '"chatgpt_user_id"[[:space:]]*:[[:space:]]*"([^"]+)"' ]]; then
        user_id="$match[1]"
    elif [[ "$payload_json" =~ '"user_id"[[:space:]]*:[[:space:]]*"([^"]+)"' ]]; then
        user_id="$match[1]"
    fi
    if [[ -z "$account_id" && "$payload_json" =~ '"chatgpt_account_id"[[:space:]]*:[[:space:]]*"([^"]+)"' ]]; then
        account_id="$match[1]"
    fi

    if [[ -z "$user_id" || -z "$account_id" ]] ||
       [[ ! "$user_id" =~ '^[A-Za-z0-9._:@-]+$' || ! "$account_id" =~ '^[A-Za-z0-9._:@-]+$' ]]; then
        print -u2 -- "无法从当前默认授权中解析有效的账户归属标识: $auth_file"
        return 1
    fi

    reply=("$user_id" "$account_id")
}

_mycodex_claim_history() {
    emulate -L zsh

    local codex_home="$1" sqlite_home="$2" auth="$3"
    local -a reply=()
    local user_id account_id state_db col_count pending_count updated_count backup escaped_backup auth_resolved

    if ! command -v sqlite3 >/dev/null 2>&1; then
        print -u2 -- '找不到 sqlite3，无法更新 state_5.sqlite。'
        return 1
    fi

    _mycodex_extract_auth_owner "$auth" || return 1
    user_id="$reply[1]"
    account_id="$reply[2]"

    sqlite_home="${sqlite_home:A}"
    state_db="$sqlite_home/state_5.sqlite"
    if [[ ! -f "$state_db" ]]; then
        print -u2 -- "找不到历史数据库: $state_db"
        return 1
    fi

    if ! col_count="$(
        sqlite3 -init /dev/null -batch -noheader -list "$state_db" <<'SQL'
.timeout 5000
SELECT count(*) FROM pragma_table_info('threads')
WHERE name IN ('creator_user_id', 'creator_account_id');
SQL
    )"; then
        print -u2 -- "读取历史数据库结构失败: $state_db"
        return 1
    fi
    if [[ "$col_count" != 2 ]]; then
        print -u2 -- "历史数据库缺少账户归属字段（threads.creator_user_id / creator_account_id）: $state_db"
        return 1
    fi

    if ! pending_count="$(
        sqlite3 -init /dev/null -batch -noheader -list "$state_db" <<SQL
.timeout 5000
SELECT count(*) FROM threads
WHERE (creator_account_id IS NOT NULL OR creator_user_id IS NOT NULL)
  AND (creator_account_id IS NOT '$account_id' OR creator_user_id IS NOT '$user_id');
SQL
    )"; then
        print -u2 -- "查询待合并的历史会话失败: $state_db"
        return 1
    fi
    if [[ "$pending_count" == 0 ]]; then
        print -- 'state_5.sqlite 中没有需要合并的其他账户历史会话。'
        return 0
    fi

    _codex_auth_restart_app_server '合并历史前需停止 app-server' || return 1

    backup="${state_db}-backup.$(date +%Y%m%d%H%M%S).$$"
    if [[ -e "$backup" || -L "$backup" ]]; then
        print -u2 -- "备份路径已存在: $backup"
        return 1
    fi
    if [[ "$backup" == *$'\n'* ]]; then
        print -u2 -- "备份路径包含不支持的换行符: $backup"
        return 1
    fi
    escaped_backup="${backup//\\/\\\\}"
    escaped_backup="${escaped_backup//\"/\\\"}"
    if ! ( umask 077; sqlite3 -init /dev/null -batch "$state_db" <<SQL
.timeout 5000
.backup "$escaped_backup"
SQL
    ); then
        rm -f -- "$backup"
        print -u2 -- "备份历史数据库失败: $state_db"
        return 1
    fi

    if ! updated_count="$(
        sqlite3 -init /dev/null -batch -noheader -list "$state_db" <<SQL
.timeout 5000
BEGIN IMMEDIATE;
UPDATE threads
SET creator_user_id = '$user_id',
    creator_account_id = '$account_id'
WHERE (creator_account_id IS NOT NULL OR creator_user_id IS NOT NULL)
  AND (creator_account_id IS NOT '$account_id' OR creator_user_id IS NOT '$user_id');
SELECT changes();
COMMIT;
SQL
    )"; then
        print -u2 -- "更新历史数据库失败；原备份保留在: $backup"
        return 1
    fi

    auth_resolved="${auth:A}"
    print -r -- "已将 ${updated_count} 条历史会话归属合并到当前默认账户: $auth_resolved"
    print -r -- "原数据库已备份至: $backup"
}

_codex_auth_is_managed_link() {
    local candidate="$1" store="$2" name="${${1:h}:t}"
    [[ "$name" =~ '^[A-Za-z0-9][A-Za-z0-9_-]*$' && "$candidate" == "$store/$name/auth.json" ]]
}

_mycodex_prepare_home() {
    emulate -L zsh

    local shared="${1:A}" account_home="${2:a}"
    local entry source_path destination
    local -a entries directories
    directories=(sessions archived_sessions log skills plugins rules memories memories_v2
                 shell_snapshots generated_images state thread-writer-locks)
    entries=(config.toml .env AGENTS.md history.jsonl session_index.jsonl "${directories[@]}")

    if [[ ! -d "$shared" || "$shared" == "$account_home" ||
          "$shared" == "$account_home/"* || "$account_home" == "$shared/"* ]]; then
        print -u2 -- "共享 Codex 目录不存在或与账户目录重叠: $shared"
        return 1
    fi
    if [[ -L "$account_home" || ( -e "$account_home" && ! -d "$account_home" ) ]]; then
        print -u2 -- "账户运行目录不是普通目录: $account_home"
        return 1
    fi
    if [[ -d "$account_home" && ! -e "$account_home/auth.json" && ! -L "$account_home/auth.json" ]]; then
        local -a existing=("$account_home"/*(DN))
        if (( ${#existing} )) && [[ ! -L "$account_home/config.toml" || "$(readlink "$account_home/config.toml")" != "$shared/config.toml" ]]; then
            print -u2 -- "账户运行目录已有内容且未由 mycodex 管理，请先检查: $account_home"
            return 1
        fi
    fi

    if [[ -L "$account_home/auth.json" || ( -e "$account_home/auth.json" && ! -f "$account_home/auth.json" ) ]]; then
        print -u2 -- "账户授权必须是目录内的普通文件: $account_home/auth.json"
        return 1
    fi

    for source_path in "$shared"/*(DN); do
        entry="${source_path:t}"
        case "$entry" in
            auth.json|auth.json.*|*.auth.json|*.auth.json.*|auth.lock|auth.sh|app-server-*|ipc|tmp|.tmp|process_manager|\
            *.sock|*.socket|*.pid|*.sqlite|*.sqlite-*|*.sqlite3|*.sqlite3-*|.DS_Store|*.tmp-*)
                continue ;;
        esac
        [[ -f "$source_path" || -d "$source_path" || -L "$source_path" ]] && entries+=("$entry")
    done
    entries=("${(@u)entries}")

    # Check every destination before making changes; never replace local records.
    for entry in "${entries[@]}"; do
        source_path="$shared/$entry"
        destination="$account_home/$entry"
        if [[ -e "$destination" || -L "$destination" ]]; then
            if [[ ! -L "$destination" || "$(readlink "$destination")" != "$source_path" ]]; then
                print -u2 -- "账户目录条目与共享链接冲突，请先检查: $destination"
                return 1
            fi
        fi
    done
    for entry in "${directories[@]}"; do
        if [[ ( -e "$shared/$entry" || -L "$shared/$entry" ) && ! -d "$shared/$entry" ]]; then
            print -u2 -- "共享条目不是目录: $shared/$entry"
            return 1
        fi
    done

    ( umask 077; mkdir -p -- "$account_home" "${(@)directories/#/$shared/}" ) || return 1
    for entry in "${entries[@]}"; do
        source_path="$shared/$entry"
        destination="$account_home/$entry"
        if [[ ! -L "$destination" ]]; then
            # A concurrent launch may have created the same link after preflight.
            ln -s -- "$source_path" "$destination" 2>/dev/null ||
                [[ -L "$destination" && "$(readlink "$destination")" == "$source_path" ]] || return 1
        fi
    done
}

mycodex() {
    emulate -L zsh

    local store="$HOME/.config/codex"
    local codex_home="${CODEX_HOME:-$HOME/.codex}"
    codex_home="${codex_home:A}"
    local auth="$codex_home/auth.json"
    local action="$1" name="$2" target current account_home
    local result
    local -a codex_args=()

    if [[ "$action" == --help ]]; then
        if (( $# != 1 )); then
            print -u2 -- '用法: mycodex --help'
            return 2
        fi
        print -r -l -- \
            '用法: mycodex info | set <账户> | new <账户> | delete <账户> | claim | codex [Codex 参数] -auth <账户> | --help' \
            '' \
            '指令:' \
            '  info          显示默认授权文件路径和各账户的 CLI home' \
            '  set <账户>    切换默认账户' \
            '  new <账户>    创建账户目录并登录，不改变默认账户' \
            '  delete <账户> 删除指定账户文件；若为当前账户，同时移除软链' \
            '  claim         将 state_5.sqlite 中已有归属的历史会话合并到当前默认账户' \
            '  codex ... -auth <账户>  使用指定账户运行 Codex，其余参数原样转发' \
            '  --help        显示本说明' \
            '' \
            '账户名只允许字母、数字、下划线和短横线，且必须以字母或数字开头。' \
            '账户文件位于 ~/.config/codex/<账户>/auth.json。' \
            '默认账户入口位于 CODEX_HOME/auth.json（默认 ~/.codex/auth.json）。' \
            '' \
            '运行 Codex:' \
            '示例: mycodex codex -auth marlinl；mycodex codex resume <id> -auth marlinl。' \
            '-auth <账户> 可放在 Codex 参数前后；必须在 -- 之前且只能指定一次。' \
            'Codex 自身的配置 profile 可使用 -p 或 --profile；-- 后的参数保持原样。' \
            '指定账户必须已创建；可用 login 重新登录，不改变默认账户。' \
            '配置、插件和会话记录与原 Codex 目录共享。' \
            '以 --no-daemon 模式运行；agents 和 --remote 与该模式不兼容。' \
            '支持 ChatGPT 和 API key 文件账户；启动时清空认证环境覆盖。' \
            '' \
            '账户管理:' \
            'Codex 需使用文件型凭据存储（cli_auth_credentials_store = "file"）。' \
            'new 登录失败可重试；已有账户可用 mycodex codex login -auth <账户> 重新登录。' \
            'set 仅替换已托管的默认授权链接；未托管文件须先手动整理。' \
            'claim 会解析当前默认 auth.json 的 ChatGPT 账户标识，停止 app-server 并备份后更新 state_5.sqlite 的非空归属会话（保留原为 NULL 的旧会话）。' \
            '改变默认账户后会停止 app-server；删除前请先退出使用该账户的 CLI 会话。'
        return 0
    fi

    if [[ "$action" == codex ]]; then
        name=''
        shift
        while (( $# )); do
            case "$1" in
                -auth)
                    if [[ -n "$name" ]] || (( $# < 2 )) || [[ ! "$2" =~ '^[A-Za-z0-9][A-Za-z0-9_-]*$' ]]; then
                        print -u2 -- '用法: mycodex codex [Codex 参数] -auth <账户>；账户必须合法且只能指定一次。'
                        return 2
                    fi
                    name="$2"
                    shift 2
                    ;;
                --)
                    codex_args+=("$@")
                    break
                    ;;
                *)
                    codex_args+=("$1")
                    shift
                    ;;
            esac
        done
        if [[ -z "$name" ]]; then
            print -u2 -- '用法: mycodex codex [Codex 参数] -auth <账户>；-auth 必须在 -- 之前。'
            return 2
        fi
    elif (( $# == 0 )) || (( $# > 2 )); then
        print -u2 -- '用法: mycodex info | set <账户> | new <账户> | delete <账户> | claim | codex [Codex 参数] -auth <账户> | --help'
        return 2
    fi

    if [[ -L "$store" || ( -e "$store" && ! -d "$store" ) ]]; then
        print -u2 -- "账户目录不是普通目录: $store"
        return 1
    fi

    case "$action" in
        info)
            if (( $# != 1 )); then
                print -u2 -- '用法: mycodex info'
                return 2
            fi
            local entry account auth_file="$auth" auth_state=''
            if [[ -L "$auth" ]]; then
                auth_file="$(readlink "$auth")"
                [[ "$auth_file" == /* ]] || auth_file="$codex_home/$auth_file"
            fi
            auth_file="${auth_file:A}"
            [[ -f "$auth_file" ]] || auth_state='（文件缺失或异常）'
            print -r -- "Codex home 授权: $auth_file$auth_state"
            local -a accounts=()
            for entry in "$store"/*(N/); do
                [[ ! -L "$entry" ]] || continue
                account="${entry:t}"
                [[ "$account" =~ '^[A-Za-z0-9][A-Za-z0-9_-]*$' ]] || continue
                if [[ -e "$entry/auth.json" || -L "$entry/auth.json" ||
                      ( -L "$entry/config.toml" && "$(readlink "$entry/config.toml")" == "$codex_home/config.toml" ) ]]; then
                    accounts+=("$account")
                fi
            done
            for account in "${(@ou)accounts}"; do
                print -r -- "CLI Codex home ($account): $store/$account"
            done
            return 0
            ;;
        claim)
            if (( $# != 1 )); then
                print -u2 -- '用法: mycodex claim'
                return 2
            fi
            _mycodex_claim_history "$codex_home" "${CODEX_SQLITE_HOME:-$codex_home}" "$auth"
            return $?
            ;;
        codex)
            ;;
        set|new|delete)
            if (( $# != 2 )) || [[ ! "$name" =~ '^[A-Za-z0-9][A-Za-z0-9_-]*$' ]]; then
                print -u2 -- "账户名只允许字母、数字、下划线和短横线，且必须以字母或数字开头: $name"
                return 2
            fi
            ;;
        *)
            print -u2 -- '用法: mycodex info | set <账户> | new <账户> | delete <账户> | claim | codex [Codex 参数] -auth <账户> | --help'
            return 2
            ;;
    esac

    account_home="$store/$name"
    target="$account_home/auth.json"
    if [[ -L "$account_home" || ( -e "$account_home" && ! -d "$account_home" ) ]]; then
        print -u2 -- "账户运行目录不是普通目录: $account_home"
        return 1
    fi
    if [[ "$codex_home" == "$account_home" || "$codex_home" == "$account_home/"* || "$account_home" == "$codex_home/"* ]]; then
        print -u2 -- '共享 Codex home 与账户目录不能重叠。'
        return 1
    fi

    if [[ "$action" == new ]]; then
        if [[ -e "$target" || -L "$target" ]]; then
            print -u2 -- "账户已存在: $name；重新登录请使用 mycodex codex login -auth $name"
            return 1
        fi
    elif [[ ! -d "$account_home" ]]; then
        print -u2 -- "账户不存在: $name；请先运行 mycodex new $name"
        return 1
    fi

    if [[ "$action" == new || "$action" == codex ]]; then
        if ! command -v codex >/dev/null 2>&1; then
            print -u2 -- '找不到 codex，请先安装 Codex CLI。'
            return 1
        fi
    fi
    _mycodex_prepare_home "$codex_home" "$account_home" || return 1

    if [[ "$action" == new || "$action" == codex ]]; then
        [[ "$action" == new ]] && codex_args=(login)
        print -u2 -- "使用账户 $name 启动 Codex CLI"
        CODEX_HOME="$account_home" CODEX_SQLITE_HOME="${CODEX_SQLITE_HOME:-$codex_home}" \
            OPENAI_API_KEY='' CODEX_API_KEY='' CODEX_ACCESS_TOKEN='' \
            command codex --no-daemon -c 'cli_auth_credentials_store="file"' "${codex_args[@]}"
        result=$?
        if [[ "$action" == new && $result == 0 && ( ! -f "$target" || -L "$target" ) ]]; then
            print -u2 -- "登录未生成普通授权文件: $target"
            return 1
        fi
        return $result
    fi

    if [[ ! -f "$target" || -L "$target" ]]; then
        print -u2 -- "账户授权不存在或不是普通文件: $target"
        return 1
    fi
    if [[ "$action" == delete ]]; then
        current=''
        if [[ -L "$auth" && "${auth:A}" == "$target" ]]; then
            current="$(readlink "$auth")"
            rm -- "$auth" || return 1
        fi
        if ! rm -- "$target"; then
            [[ -n "$current" ]] && ln -s -- "$current" "$auth"
            return 1
        fi
        print -- "已删除账户授权: $name（保留运行目录和记录）"
        [[ -z "$current" ]] || _codex_auth_restart_app_server
        return $?
    fi

    if [[ -L "$auth" && "$(readlink "$auth")" == "$target" ]]; then
        print -- "当前已是账户: $name"
        return 0
    fi

    if [[ -e "$auth" || -L "$auth" ]]; then
        if [[ ! -L "$auth" ]] || ! _codex_auth_is_managed_link "$(readlink "$auth")" "$store"; then
            print -u2 -- "默认授权未由 mycodex 管理，请先整理到账户目录，不会覆盖: $auth"
            return 1
        fi
        current="$(readlink "$auth")"
        rm -- "$auth" || return 1
    fi

    if ! ln -s -- "$target" "$auth"; then
        [[ -n "$current" ]] && ln -s -- "$current" "$auth"
        return 1
    fi

    print -- "已切换到: $name"
    _codex_auth_restart_app_server
}
