#!/usr/bin/env python3
"""Shopify商品の在庫を確認し、在庫が復活していたら ntfy でスマホに通知する。

環境変数:
  NTFY_TOPIC     通知先の ntfy トピック名（必須。推測されにくい名前にする）
  NTFY_SERVER    ntfy サーバー（省略時 https://ntfy.sh）
  NOTIFIED_FLAG  通知済みフラグファイルのパス（Mac/launchd 用。省略時はフラグを使わない）
                 指定時は、通知後にこのファイルを作成し、以後は確認・通知をスキップする。
                 監視を再開するときはこのファイルを削除する。

使い方:
  python3 check_stock.py                # 在庫確認（在庫ありなら通知）
  python3 check_stock.py --test-notify  # 在庫に関係なくテスト通知を送る
"""

import datetime
import json
import os
import sys
import urllib.request

PRODUCT_JSON_URL = "https://linefriendssquare.jp/products/100036197.js"
PRODUCT_PAGE_URL = "https://linefriendssquare.jp/products/100036197?variant=55776521158729"
VARIANT_ID = 55776521158729

USER_AGENT = "Mozilla/5.0 (stock-watcher)"
TIMEOUT_SEC = 20
JST = datetime.timezone(datetime.timedelta(hours=9))


def log(message):
    """日時（JST）付きで1行出力する。"""
    now = datetime.datetime.now(JST).strftime("%Y-%m-%d %H:%M:%S")
    print(f"{now} {message}", flush=True)


def fetch_variant():
    """商品JSONを取得し、対象バリアントの dict と商品名を返す。"""
    req = urllib.request.Request(PRODUCT_JSON_URL, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=TIMEOUT_SEC) as res:
        data = json.load(res)
    for v in data.get("variants", []):
        if v.get("id") == VARIANT_ID:
            return v, data.get("title", "")
    raise RuntimeError(f"variant {VARIANT_ID} が見つかりません")


def notify(title, message):
    """ntfy に JSON 形式で通知する（日本語タイトルを安全に送るため JSON で送信）。"""
    topic = os.environ.get("NTFY_TOPIC")
    if not topic:
        raise RuntimeError("環境変数 NTFY_TOPIC が設定されていません")
    server = os.environ.get("NTFY_SERVER", "https://ntfy.sh").rstrip("/")
    payload = {
        "topic": topic,
        "title": title,
        "message": message,
        "click": PRODUCT_PAGE_URL,
        "priority": 5,
        "tags": ["tada"],
    }
    req = urllib.request.Request(
        server + "/",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "User-Agent": USER_AGENT},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=TIMEOUT_SEC) as res:
        res.read()


def set_github_output(key, value):
    """GitHub Actions 上で実行されている場合、後続ステップ用の出力を書き出す。"""
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"{key}={value}\n")


def main():
    if "--test-notify" in sys.argv:
        notify("テスト通知", "stock-watcher からのテスト通知です。タップで商品ページを開きます。")
        log("テスト通知を送信しました")
        return 0

    notified_flag = os.environ.get("NOTIFIED_FLAG")
    if notified_flag and os.path.exists(notified_flag):
        log(f"通知済みのためスキップ（再開するには {notified_flag} を削除）")
        return 0

    try:
        variant, product_title = fetch_variant()
    except Exception as e:  # 取得失敗時は通知せずログのみ
        msg = f"在庫情報の取得に失敗しました: {e}"
        if os.environ.get("GITHUB_ACTIONS"):
            print(f"::warning::{msg}", flush=True)  # GitHub の注釈は行頭必須
        log(f"WARNING {msg}")
        set_github_output("in_stock", "false")
        return 0

    available = bool(variant.get("available"))
    log(f"{product_title} / available={available}")
    set_github_output("in_stock", "true" if available else "false")

    if available:
        notify("在庫復活！", f"{product_title} が購入可能になりました。タップで商品ページを開きます。")
        log("通知を送信しました")
        if notified_flag:
            with open(notified_flag, "w", encoding="utf-8") as f:
                f.write(datetime.datetime.now(JST).isoformat() + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
