#!/usr/bin/env bash
# 上线迁移：把测试库的账户（运维手册 7.1）、规则（运维手册 7.2）带到正式库。在【库机】执行：
#
#   sudo bash go_live.sh accounts check                    # 7.1 第 2 步：只检查，不改库
#   sudo bash go_live.sh accounts run --same-secret 1      # 7.1 第 3、4 步：检查 → 确认备份 → 同步 → 核对
#   sudo bash go_live.sh accounts verify                   # 7.1 第 4 步：只核对
#   sudo bash go_live.sh rules check                       # 7.2 第 2 步
#   sudo bash go_live.sh rules run                         # 7.2 第 3、4 步
#   sudo bash go_live.sh rules verify                      # 7.2 第 4 步（正式库出号前再执行一次）
#
# 参数：
#   --src <库名>          测试库，默认 sn_test
#   --dst <库名>          正式库，默认 sn_prod
#   --backup <文件>       正式库的备份文件，默认 /backup/dump/<正式库>_before_copy_<accounts|rules>.sql
#   --same-secret 1|0     accounts run 必填：正式、测试环境 .env 的 SN_SECRET 相同填 1，不同填 0
#   --yes                 run 时不再询问确认
#
# 备份不在脚本里做（手册第 1 步手工 mysqldump）；run 开始前检查备份文件存在、是 24 小时内对正式库做的完整备份。
# SQL 在同目录的 sql/ 下（__SRC__ / __DST__ 换成库名）；同步在一个事务里，出错整体回滚。
# 连接 MySQL 默认用 sudo 下的 mysql（本机 root）；GO_LIVE_MYSQL 可换成别的命令（只用于测试）。
#
# 退出码：0 通过；1 检查 / 核对有问题或执行失败；2 参数错误。
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SQL_DIR="$HERE/sql"
MYSQL_CMD="${GO_LIVE_MYSQL:-mysql}"
BACKUP_MAX_AGE=$((24 * 3600))

usage() {
  sed -n '2,22p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
  exit 0
}

fail_usage() {
  echo "参数错误：$1" >&2
  echo "用法见：bash go_live.sh --help" >&2
  exit 2
}

[[ $# -ge 1 && ( $1 == -h || $1 == --help ) ]] && usage
[[ $# -ge 2 ]] || fail_usage "要写「方面」和「动作」，如 rules check"
ASPECT=$1
ACTION=$2
shift 2

SRC=sn_test
DST=sn_prod
BACKUP=""
SAME=""
YES=0
while [[ $# -gt 0 ]]; do
  case $1 in
    --src) [[ $# -ge 2 ]] || fail_usage "--src 后面要写库名"; SRC=$2; shift 2 ;;
    --dst) [[ $# -ge 2 ]] || fail_usage "--dst 后面要写库名"; DST=$2; shift 2 ;;
    --backup) [[ $# -ge 2 ]] || fail_usage "--backup 后面要写文件"; BACKUP=$2; shift 2 ;;
    --same-secret) [[ $# -ge 2 ]] || fail_usage "--same-secret 后面要写 1 或 0"; SAME=$2; shift 2 ;;
    --yes) YES=1; shift ;;
    -h | --help) usage ;;
    *) fail_usage "不认识的参数 $1" ;;
  esac
done

case $ASPECT in
  accounts) TITLE="账户与 MES 对接配置（运维手册 7.1）" ;;
  rules) TITLE="规则、前缀水位与历史用量（运维手册 7.2，不带号）" ;;
  *) fail_usage "方面只能是 accounts（账户，7.1）或 rules（规则，7.2）" ;;
esac
case $ACTION in
  check | run | verify) ;;
  *) fail_usage "动作只能是 check（检查）、run（执行）、verify（核对）" ;;
esac
for name in "$SRC" "$DST"; do
  [[ $name =~ ^[A-Za-z0-9_]+$ ]] || fail_usage "库名只能是字母、数字、下划线：$name"
done
[[ $SRC != "$DST" ]] || fail_usage "测试库和正式库不能是同一个库"
if [[ $ASPECT == accounts && $ACTION == run ]]; then
  [[ $SAME == 0 || $SAME == 1 ]] || fail_usage "accounts run 要写 --same-secret 1（两边 SN_SECRET 相同）或 --same-secret 0（不同）"
fi
[[ -n $BACKUP ]] || BACKUP="/backup/dump/${DST}_before_copy_${ASPECT}.sql"

ERR=$(mktemp)
trap 'rm -f "$ERR"' EXIT

# SQL 文件换上库名
render() {
  sed -e 's/\r$//' -e "s/__SRC__/$SRC/g" -e "s/__DST__/$DST/g" -e "s/__SAME_SECRET__/${SAME:-0}/g" "$SQL_DIR/$1"
}

# 执行检查类 SQL：每行一个问题（第一列编号，第二列说明），没有输出 = 通过
run_checks() {
  local file=$1 out
  if ! out=$(render "$file" | $MYSQL_CMD --default-character-set=utf8mb4 -N -B 2>"$ERR"); then
    echo "  ✗ 执行 $file 出错："
    sed 's/^/    /' "$ERR"
    return 1
  fi
  if [[ -z $out ]]; then
    echo "  ✓ 全部通过"
    return 0
  fi
  while IFS=$'\t' read -r id msg; do
    echo "  ✗ [$id] $msg"
  done <<<"$out"
  return 1
}

# 显示正式库现状（表格），供人工核对
show_report() {
  if ! render "${ASPECT}_report.sql" | $MYSQL_CMD --default-character-set=utf8mb4 -t 2>"$ERR"; then
    echo "  ✗ 执行 ${ASPECT}_report.sql 出错："
    sed 's/^/    /' "$ERR"
    return 1
  fi
}

do_check() {
  echo "== 检查（手册第 2 步）"
  if ! run_checks "${ASPECT}_check.sql"; then
    echo
    if [[ $ASPECT == rules ]]; then
      echo "检查没通过，不要执行 run。[2b] 正式库已有规则 / 号：已经同步过，要重新迁移时先清空正式库（运维手册 8.1）。"
      echo "[2c] 有连接：停掉两边的后端（docker compose stop api），关掉连着的 Navicat 等。"
    else
      echo "检查没通过，不要执行 run。[2] 结构不同：测试库是按旧版建表脚本建的，联系开发。"
    fi
    return 1
  fi
}

do_verify() {
  echo "== 核对（手册第 4 步）"
  local ok=0
  run_checks "${ASPECT}_verify.sql" || ok=1
  echo
  echo "== 正式库现状"
  show_report || ok=1
  if [[ $ok -ne 0 ]]; then
    echo "核对有需处理的项，按运维手册 $([[ $ASPECT == rules ]] && echo 7.2 || echo 7.1) 第 4 步下面的说明处理。"
  fi
  return $ok
}

check_backup() {
  echo "== 正式库备份（手册第 1 步，手工 mysqldump）"
  if [[ ! -s $BACKUP ]]; then
    echo "  ✗ 没有备份文件 $BACKUP：先按手册第 1 步备份正式库（或用 --backup 指定备份文件）"
    return 1
  fi
  local now mtime
  now=$(date +%s)
  mtime=$(stat -c %Y "$BACKUP")
  if ((now - mtime > BACKUP_MAX_AGE)); then
    echo "  ✗ 备份文件 $BACKUP 是 $(date -d "@$mtime" '+%F %T') 的，超过 24 小时：重新备份"
    return 1
  fi
  if ! head -c 4096 "$BACKUP" | grep -qE "Database: ${DST}[[:space:]]*$"; then
    echo "  ✗ 备份文件 $BACKUP 不是正式库 $DST 的 mysqldump 备份"
    return 1
  fi
  if ! tail -c 512 "$BACKUP" | grep -q "Dump completed"; then
    echo "  ✗ 备份文件 $BACKUP 不完整（没有 Dump completed）：重新备份"
    return 1
  fi
  echo "  ✓ $BACKUP（$(date -d "@$mtime" '+%F %T')，$(du -h "$BACKUP" | cut -f1)）"
}

do_run() {
  do_check || return 1
  echo
  check_backup || return 1
  echo
  echo "将同步：$TITLE"
  echo "  测试库 $SRC → 正式库 $DST"
  [[ $ASPECT == accounts ]] && echo "  SN_SECRET 两边$([[ $SAME == 1 ]] && echo 相同：带 MES 接口账户密钥与推送凭证 || echo 不同：不带密钥与推送凭证，之后在页面重置 / 重填)"
  [[ $ASPECT == rules ]] && echo "  切换后测试环境不能再出号（再出号会与正式库重复）"
  if [[ $YES -ne 1 ]]; then
    local ans
    read -r -p "确认执行请输入 yes：" ans
    if [[ $ans != yes ]]; then
      echo "没有执行。"
      return 1
    fi
  fi
  echo
  echo "== 同步（手册第 3 步，一个事务）"
  if ! render "${ASPECT}_run.sql" | $MYSQL_CMD --default-character-set=utf8mb4 -N -B 2>"$ERR"; then
    echo "  ✗ 执行失败，事务已回滚，正式库没有改动："
    sed 's/^/    /' "$ERR"
    return 1
  fi
  echo "  ✓ 已提交"
  echo
  do_verify
}

echo "上线迁移：$TITLE"
echo "测试库 $SRC → 正式库 $DST"
echo
case $ACTION in
  check) do_check && echo && echo "检查通过，可以执行 run。" ;;
  verify) do_verify && echo && echo "核对通过。" ;;
  run) do_run && echo && echo "完成。按运维手册第 5 步在页面核对。" ;;
esac
