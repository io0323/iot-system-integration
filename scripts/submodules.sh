#!/bin/sh
# submodule（作品の中のものも含む）の更新・記録・確認（ホストで動かす。git だけを使う）。
#   scripts/submodules.sh update   git submodule update --init --recursive で、記録されたコミットにそろえてから lock を書く
#   scripts/submodules.sh lock     versions.lock.md の「実際の固定」の表を、今の submodule から書き出す
#   scripts/submodules.sh check    versions.lock.md と実際の submodule が一致するか確かめる（違えば終了コード 1）
# submodule の更新は必ず update（--init --recursive）で行う。作品の中の submodule（作品ごとの共通仕様の版）が
# 古いままになるのを防ぐため。作品ごとに共通仕様の版が違うのは正常なので、そろえることは強制しない。
# check で見ること：
#   1. 初期化されていない・記録されたコミットと違う submodule がない（git submodule status --recursive の先頭が空白）
#   2. 「実際の固定」の表が、今の submodule から書き出したものと同じ
#   3. 上の手で書く表（共通仕様と作品01〜03）のコミットが、実際の submodule と同じ
set -eu

ROOT=$(cd "$(dirname "$0")/.." && pwd)
LOCK=$ROOT/versions.lock.md
BEGIN='<!-- submodules:begin（scripts/submodules.sh lock が書く。手で直さない） -->'
END='<!-- submodules:end -->'

say() { printf '%s\n' "$*" >&2; }

# 今の submodule の表（Markdown）。tag はそのコミットに付いたタグ（なければ「（タグなし）」）
table() {
  echo "| パス | 入れ物 | タグ | コミット |"
  echo "|---|---|---|---|"
  git -C "$ROOT" submodule status --recursive | while read -r line; do
    sha=$(printf '%s' "$line" | sed 's/^[-+U ]//' | cut -d' ' -f1)
    path=$(printf '%s' "$line" | sed 's/^[-+U ]//' | cut -d' ' -f2)
    tag=$(git -C "$ROOT/$path" tag --points-at HEAD 2>/dev/null | sort -V | tail -n 1)
    case $path in
    external/*/*) owner=$(printf '%s' "$path" | cut -d/ -f2) ;;
    *) owner="（このリポジトリ）" ;;
    esac
    echo "| \`$path\` | $owner | ${tag:-（タグなし）} | \`$sha\` |"
  done
}

# versions.lock.md の BEGIN〜END の間（印の行は含まない）
current_section() {
  awk -v b="$BEGIN" -v e="$END" '$0 == e { inside = 0 } inside { print } $0 == b { inside = 1 }' "$LOCK"
}

write_lock() {
  grep -qxF "$BEGIN" "$LOCK" || { say "versions.lock.md に印がない：$BEGIN"; exit 1; }
  grep -qxF "$END" "$LOCK" || { say "versions.lock.md に印がない：$END"; exit 1; }
  new=$(mktemp)
  table >"$new"
  out=$(mktemp)
  awk -v b="$BEGIN" -v e="$END" -v f="$new" '
    $0 == b { print; while ((getline l < f) > 0) print l; skip = 1; next }
    $0 == e { skip = 0 }
    !skip { print }
  ' "$LOCK" >"$out"
  mv "$out" "$LOCK"
  rm -f "$new"
  say "versions.lock.md の「実際の固定」を書き出した"
}

check() {
  ok=0
  bad=$(git -C "$ROOT" submodule status --recursive | grep -v '^ ' || true)
  if [ -n "$bad" ]; then
    say "submodule が記録されたコミットと違う、または初期化されていない（scripts/submodules.sh update で直す）："
    say "$bad"
    ok=1
  fi
  if [ "$(table)" != "$(current_section)" ]; then
    say "versions.lock.md の「実際の固定」が今の submodule と違う（scripts/submodules.sh lock で書き出し、差分を確かめてコミットする）："
    was=$(mktemp)
    now=$(mktemp)
    current_section >"$was"
    table >"$now"
    diff -u "$was" "$now" >&2 || true
    rm -f "$was" "$now"
    ok=1
  fi
  # 手で書く表（BEGIN より前）：| `external/...` | 作品 | device_id | タグ | `コミット` |
  # パイプの中で読むと、ループの中の失敗や ok=1 が外に伝わらないので、一時ファイルから読む
  rows=$(mktemp)
  awk -v b="$BEGIN" '$0 == b { exit } /^\| `external\/[^\/`]+` \|/ { print }' "$LOCK" >"$rows"
  if [ ! -s "$rows" ]; then
    say "versions.lock.md に手で書く表（| \`external/...\` | 作品 | device_id | タグ | \`コミット\` |）がない"
    ok=1
  fi
  while IFS='|' read -r _ p _ _ tag sha _; do
    p=$(printf '%s' "$p" | tr -d ' `')
    sha=$(printf '%s' "$sha" | tr -d ' `')
    tag=$(printf '%s' "$tag" | tr -d ' ')
    actual=$(git -C "$ROOT/$p" rev-parse HEAD 2>/dev/null || echo "（なし）")
    if [ "$actual" != "$sha" ]; then
      say "versions.lock.md の ${p}（${tag}、${sha}）と実際（${actual}）が違う"
      ok=1
    elif ! git -C "$ROOT/$p" tag --points-at HEAD | grep -qxF "$tag"; then
      say "versions.lock.md の ${p} のタグ ${tag} が、実際のコミットに付いていない"
      ok=1
    fi
  done <"$rows"
  rm -f "$rows"
  if [ $ok -ne 0 ]; then
    say "versions.lock.md と submodule が一致しないので止める"
    exit 1
  fi
  say "versions.lock.md と submodule（中のものも含む）は一致している"
}

case ${1:?update|lock|check} in
update)
  git -C "$ROOT" submodule sync --recursive >/dev/null
  git -C "$ROOT" submodule update --init --recursive
  write_lock
  ;;
lock) write_lock ;;
check) check ;;
*)
  say "知らない操作：$1"
  exit 2
  ;;
esac
