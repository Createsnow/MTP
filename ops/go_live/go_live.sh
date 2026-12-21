#!/usr/bin/env bash
# 上线迁移：把测试库整库带到正式库（运维手册第 4 章）。在【数据库服务器】执行：
#
#   sudo bash go_live.sh check     # 4.3 第 5 步：只检查，不改库
#   sudo bash go_live.sh run       # 4.3 第 6 步：检查 → 复制 → 核对
#   sudo bash go_live.sh verify    # 4.3 第 7 步：只核对
#
# 带哪些表：正式库里除登记管理（rpt_ 开头）和建表记录（flyway_schema_history）之外的全部表，整表复制、id 不变。
# 正式库这些表里原有的行（首次启动建的系统管理员、操作日志等）先清掉，复制后与测试库完全相同。
# 登记管理不迁移：正式库的登记管理表保持原样（首次启动建的空表与默认选项）。
# 正式库须先由要上线的版本启动过一次（按新版建表脚本建好表）；复制前比对两边的表、字段、索引，不同则不执行。
#
# 参数：
#   --src <库名>   测试库，默认 sn_test
#   --dst <库名>   正式库，默认 sn_prod
#   --yes          run 时不再询问确认
#
# 脚本不做、也不检查备份：备份是手册里单独的一步，执行 run 之前手工做。
# 复制在一个事务里，出错整体回滚；自增值对齐在提交后另执行（ALTER 会隐式提交）。
# 连接 MySQL 默认用 sudo 下的 mysql（本机 root）；GO_LIVE_MYSQL 可换成别的命令（只用于测试）。
#
# 退出码：0 通过；1 检查 / 核对有问题或执行失败；2 参数错误。
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SQL_DIR="$HERE/sql"
MYSQL_CMD="${GO_LIVE_MYSQL:-mysql}"

usage() {
  sed -n '2,22p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
  exit 0
}

fail_usage() {
  echo "参数错误：$1" >&2
  echo "用法见：bash go_live.sh --help" >&2
  exit 2
}

[[ $# -ge 1 && ($1 == -h || $1 == --help) ]] && usage
[[ $# -ge 1 ]] || fail_usage "要写动作：check、run 或 verify"
ACTION=$1
shift

SRC=sn_test
DST=sn_prod
YES=0
while [[ $# -gt 0 ]]; do
  case $1 in
    --src) [[ $# -ge 2 ]] || fail_usage "--src 后面要写库名"; SRC=$2; shift 2 ;;
    --dst) [[ $# -ge 2 ]] || fail_usage "--dst 后面要写库名"; DST=$2; shift 2 ;;
    --yes) YES=1; shift ;;
    -h | --help) usage ;;
    *) fail_usage "不认识的参数 $1" ;;
  esac
done

case $ACTION in
  check | run | verify) ;;
  *) fail_usage "动作只能是 check（检查）、run（执行）、verify（核对）" ;;
esac
for name in "$SRC" "$DST"; do
  [[ $name =~ ^[A-Za-z0-9_]+$ ]] || fail_usage "库名只能是字母、数字、下划线：$name"
done
[[ $SRC != "$DST" ]] || fail_usage "测试库和正式库不能是同一个库"

ERR=$(mktemp)
trap 'rm -f "$ERR"' EXIT

mysql_run() {
  $MYSQL_CMD --default-character-set=utf8mb4 "$@" 2>"$ERR"
}

# SQL 文件换上库名
render() {
  sed -e 's/\r$//' -e "s/__SRC__/$SRC/g" -e "s/__DST__/$DST/g" "$SQL_DIR/$1"
}

# 要复制的表：正式库里除登记管理（rpt_）和建表记录之外的全部表（结构检查保证测试库的表与之相同）
TABLES=()
load_tables() {
  local out
  out=$(mysql_run -N -B -e "SELECT table_name FROM information_schema.tables WHERE table_schema = '$DST' \
AND table_type = 'BASE TABLE' AND table_name NOT LIKE 'rpt\\_%' AND table_name <> 'flyway_schema_history' \
ORDER BY table_name") || return 1
  mapfile -t TABLES <<<"$out"
  [[ -n ${TABLES[0]:-} ]]
}

# 复制：一个事务，先清正式库的表再整表复制
gen_run() {
  echo "SET NAMES utf8mb4;"
  echo "SET SESSION sql_mode = CONCAT_WS(',', NULLIF(@@SESSION.sql_mode, ''), 'NO_AUTO_VALUE_ON_ZERO');"
  echo "START TRANSACTION;"
  local t
  for t in "${TABLES[@]}"; do
    echo "DELETE FROM \`$DST\`.\`$t\`;"
    echo "INSERT INTO \`$DST\`.\`$t\` SELECT * FROM \`$SRC\`.\`$t\`;"
  done
  echo "COMMIT;"
}

# 自增值对齐（提交后）：正式库各表的自增值提到测试库的值，测试期删掉的行的 id（如删号存档里的号池 id）不再给新行
gen_post() {
  local list out
  list=$(printf "'%s'," "${TABLES[@]}")
  out=$(mysql_run -N -B -e "SET SESSION information_schema_stats_expiry = 0; \
SELECT CONCAT('ALTER TABLE \`$DST\`.\`', table_name, '\` AUTO_INCREMENT = ', auto_increment, ';') \
FROM information_schema.tables WHERE table_schema = '$SRC' AND auto_increment IS NOT NULL \
AND table_name IN (${list%,}) ORDER BY table_name") || return 1
  echo "$out"
}

# 核对行数：每张表两边行数相同
gen_counts() {
  local t first=1
  for t in "${TABLES[@]}"; do
    [[ $first -eq 1 ]] || echo "UNION ALL"
    first=0
    echo "SELECT '4a', CONCAT('$t：测试库 ', x.a, ' 行，正式库 ', x.b, ' 行') FROM (SELECT (SELECT COUNT(*) FROM \`$SRC\`.\`$t\`) a, (SELECT COUNT(*) FROM \`$DST\`.\`$t\`) b) x WHERE x.a <> x.b"
  done
  echo ";"
}

# 执行检查类 SQL（标准输入）：每行一个问题（第一列编号，第二列说明），没有输出 = 通过
run_checks() {
  local name=$1 out
  if ! out=$(mysql_run -N -B); then
    echo "  ✗ 执行 $name 出错："
    sed 's/^/    /' "$ERR"
    return 1
  fi
  if [[ -z $out ]]; then
    echo "  ✓ $name 通过"
    return 0
  fi
  while IFS=$'\t' read -r id msg; do
    echo "  ✗ [$id] $msg"
  done <<<"$out"
  return 1
}

# 显示正式库现状（表格），供人工核对
show_report() {
  if ! render report.sql | mysql_run -t; then
    echo "  ✗ 执行 report.sql 出错："
    sed 's/^/    /' "$ERR"
    return 1
  fi
}

do_check() {
  echo "== 检查（手册 4.3 第 5 步）"
  # 先只查 information_schema（表不全时后面的查询会出错）
  if ! render check_schema.sql | run_checks "正式库已启动、两库结构相同"; then
    echo
    echo "检查没通过，不要执行 run。按运维手册 4.4「检查项处理」表处理。"
    return 1
  fi
  if ! render check.sql | run_checks "正式库没投入使用、两库没有连接"; then
    echo
    echo "检查没通过，不要执行 run。按运维手册 4.4「检查项处理」表处理。"
    return 1
  fi
  if ! load_tables; then
    echo "  ✗ 读取正式库的表出错："
    sed 's/^/    /' "$ERR"
    return 1
  fi
  echo "  要复制的表 ${#TABLES[@]} 张（登记管理、建表记录除外）"
}

do_verify() {
  echo "== 核对（手册 4.3 第 7 步）"
  local ok=0
  if [[ ${#TABLES[@]} -eq 0 ]] && ! load_tables; then
    echo "  ✗ 读取正式库的表出错（正式库还没建表？）："
    sed 's/^/    /' "$ERR"
    return 1
  fi
  gen_counts | run_checks "各表行数相同" || ok=1
  render verify.sql | run_checks "自增值不低于测试库" || ok=1
  echo
  echo "== 正式库现状"
  show_report || ok=1
  if [[ $ok -ne 0 ]]; then
    echo "核对有需处理的项，按运维手册 4.4「检查项处理」表处理。"
  fi
  return $ok
}

do_run() {
  do_check || return 1
  echo
  echo "将整库复制：测试库 $SRC → 正式库 $DST（${#TABLES[@]} 张表；登记管理、建表记录不动）"
  echo "  正式库这些表原有的数据（系统管理员、操作日志等）会被测试库的替换"
  echo "  切换后测试环境不能再出号、分配、推送（之后在测试环境做的不会带到正式库，再出号会与正式库重复）"
  if [[ $YES -ne 1 ]]; then
    local ans
    read -r -p "确认执行请输入 yes：" ans
    if [[ $ans != yes ]]; then
      echo "没有执行。"
      return 1
    fi
  fi
  echo
  echo "== 复制（手册 4.3 第 6 步，一个事务）"
  if ! gen_run | mysql_run -N -B; then
    echo "  ✗ 执行失败，事务已回滚，正式库没有改动："
    sed 's/^/    /' "$ERR"
    return 1
  fi
  echo "  ✓ 已提交"
  # 提交后的一步：自增值对齐（ALTER 会隐式提交、不能放进事务）。出错时数据已提交，不能说「回滚」
  local post
  if ! post=$(gen_post) || ! mysql_run -N -B <<<"$post"; then
    echo "  ✗ 数据已提交，但提交后的一步（自增值对齐）执行失败，不要重跑 run："
    sed 's/^/    /' "$ERR"
    echo
    do_verify || true
    echo "按运维手册 4.4「检查项处理」表处理核对报出的项。"
    return 1
  fi
  echo "  ✓ 自增值已对齐"
  echo
  do_verify
}

echo "上线迁移：测试库整库 → 正式库（运维手册第 4 章）"
echo "测试库 $SRC → 正式库 $DST"
echo
case $ACTION in
  check) do_check && echo && echo "检查通过，可以执行 run。" ;;
  verify) do_verify && echo && echo "核对通过。" ;;
  run) do_run && echo && echo "完成。按运维手册 4.3 第 7 步起继续。" ;;
esac
