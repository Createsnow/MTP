#!/usr/bin/env bash
# 上线迁移：把测试库的账户（运维手册 4.3）、规则与号池（4.4）带到正式库。在【数据库服务器】执行：
#
#   sudo bash go_live.sh accounts check                    # 4.3.2 第 3 步：只检查，不改库
#   sudo bash go_live.sh accounts run --same-secret 1      # 4.3.2 第 4 步：检查 → 同步 → 核对
#   sudo bash go_live.sh accounts verify                   # 4.3.2 第 5 步：只核对
#   sudo bash go_live.sh sn check                          # 4.4.3 第 5 步
#   sudo bash go_live.sh sn run                            # 4.4.3 第 6 步
#   sudo bash go_live.sh sn verify                         # 4.4.3 第 7、10 步（第 10 步：正式库出号前）
#
# 号池只带已分配给组织的号（已分配、待推送、已推送；待分配的号与删号存档不带）。登记管理（SN号登记、0832箱号登记、0832托号登记、报告命名排号）不迁移，正式库从空表开始。
#
# 参数：
#   --src <库名>          测试库，默认 sn_test
#   --dst <库名>          正式库，默认 sn_prod
#   --same-secret 1|0     accounts run 必填：正式、测试环境 .env 的 SN_SECRET 相同填 1，不同填 0
#   --yes                 run 时不再询问确认
#
# 脚本不做、也不检查备份：备份是手册里单独的一步，执行 run 之前手工做。
# SQL 在同目录的 sql/ 下（__SRC__ / __DST__ 换成库名）；同步在一个事务里，出错整体回滚（sn 的自增值对齐在提交后另执行）。
# 连接 MySQL 默认用 sudo 下的 mysql（本机 root）；GO_LIVE_MYSQL 可换成别的命令（只用于测试）。
#
# 退出码：0 通过；1 检查 / 核对有问题或执行失败；2 参数错误。
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SQL_DIR="$HERE/sql"
MYSQL_CMD="${GO_LIVE_MYSQL:-mysql}"

usage() {
  sed -n '2,23p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
  exit 0
}

fail_usage() {
  echo "参数错误：$1" >&2
  echo "用法见：bash go_live.sh --help" >&2
  exit 2
}

[[ $# -ge 1 && ( $1 == -h || $1 == --help ) ]] && usage
[[ $# -ge 2 ]] || fail_usage "要写「方面」和「动作」，如 sn check"
ASPECT=$1
ACTION=$2
shift 2

SRC=sn_test
DST=sn_prod
SAME=""
YES=0
while [[ $# -gt 0 ]]; do
  case $1 in
    --src) [[ $# -ge 2 ]] || fail_usage "--src 后面要写库名"; SRC=$2; shift 2 ;;
    --dst) [[ $# -ge 2 ]] || fail_usage "--dst 后面要写库名"; DST=$2; shift 2 ;;
    --same-secret) [[ $# -ge 2 ]] || fail_usage "--same-secret 后面要写 1 或 0"; SAME=$2; shift 2 ;;
    --yes) YES=1; shift ;;
    -h | --help) usage ;;
    *) fail_usage "不认识的参数 $1" ;;
  esac
done

case $ASPECT in
  accounts) STEPS=4.3.2 CODES=4.3.3 STEP_CHECK=3 STEP_RUN=4 STEP_VERIFY=5 NEXT="第 6 步在页面核对" TITLE="账户与 MES 对接配置（运维手册 4.3）" ;;
  sn) STEPS=4.4.3 CODES=4.4.4 STEP_CHECK=5 STEP_RUN=6 STEP_VERIFY=7 NEXT="第 8 步启动正式环境、第 9 步在页面核对" TITLE="规则与号池（运维手册 4.4）" ;;
  *) fail_usage "方面只能是 accounts（账户，4.3）或 sn（规则与号池，4.4）" ;;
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
  echo "== 检查（手册 $STEPS 第 $STEP_CHECK 步）"
  if ! run_checks "${ASPECT}_check.sql"; then
    echo
    echo "检查没通过，不要执行 run。按运维手册 $CODES「检查项处理」表处理。"
    return 1
  fi
}

do_verify() {
  echo "== 核对（手册 $STEPS 第 $STEP_VERIFY 步）"
  local ok=0
  run_checks "${ASPECT}_verify.sql" || ok=1
  echo
  echo "== 正式库现状"
  show_report || ok=1
  if [[ $ok -ne 0 ]]; then
    echo "核对有需处理的项，按运维手册 $CODES「检查项处理」表处理。"
  fi
  return $ok
}

do_run() {
  do_check || return 1
  echo
  echo "将同步：$TITLE"
  echo "  测试库 $SRC → 正式库 $DST"
  [[ $ASPECT == accounts ]] && echo "  SN_SECRET 两边$([[ $SAME == 1 ]] && echo 相同：带 MES 接口账户密钥与推送凭证 || echo 不同：不带密钥与推送凭证，之后在页面重置 / 重填)"
  [[ $ASPECT == sn ]] && echo "  切换后测试环境不能再出号、分配、推送（之后在测试环境做的不会带到正式库，再出号会与正式库重复）"
  if [[ $YES -ne 1 ]]; then
    local ans
    read -r -p "确认执行请输入 yes：" ans
    if [[ $ans != yes ]]; then
      echo "没有执行。"
      return 1
    fi
  fi
  echo
  echo "== 同步（手册 $STEPS 第 $STEP_RUN 步，一个事务）"
  if ! render "${ASPECT}_run.sql" | $MYSQL_CMD --default-character-set=utf8mb4 -N -B 2>"$ERR"; then
    echo "  ✗ 执行失败，事务已回滚，正式库没有改动："
    sed 's/^/    /' "$ERR"
    return 1
  fi
  echo "  ✓ 已提交"
  # 事务提交后的一步（sn：自增值对齐，ALTER 会隐式提交、不能放进事务）。出错时数据已提交，不能说「回滚」
  if [[ -f $SQL_DIR/${ASPECT}_run_post.sql ]]; then
    if ! render "${ASPECT}_run_post.sql" | $MYSQL_CMD --default-character-set=utf8mb4 -N -B 2>"$ERR"; then
      echo "  ✗ 数据已提交，但提交后的一步（${ASPECT}_run_post.sql）执行失败，不要重跑 run："
      sed 's/^/    /' "$ERR"
      echo
      do_verify
      echo "按运维手册 $CODES「检查项处理」表处理核对报出的项。"
      return 1
    fi
    echo "  ✓ 自增值已对齐"
  fi
  echo
  do_verify
}

echo "上线迁移：$TITLE"
echo "测试库 $SRC → 正式库 $DST"
echo
case $ACTION in
  check) do_check && echo && echo "检查通过，可以执行 run。" ;;
  verify) do_verify && echo && echo "核对通过。" ;;
  run) do_run && echo && echo "完成。按运维手册 $STEPS $NEXT。" ;;
esac
