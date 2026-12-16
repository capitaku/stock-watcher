#!/usr/bin/env python3
"""Shopify商品の在庫を確認し、在庫が復活していたら ntfy でスマホに通知する。

監視する商品は、商品ページのURLを1行に1つ書いたリストで指定する（# で始まる行は無視）。
URLに ?variant= があればそのバリアント、なければいずれかのバリアントが在庫ありで通知する。

環境変数:
  NTFY_TOPIC      通知先の ntfy トピック名（必須。推測されにくい名前にする）
  NTFY_SERVER     ntfy サーバー（省略時 https://ntfy.sh）
  PRODUCTS        商品URLリスト（改行区切り）。指定時は PRODUCTS_FILE より優先（GitHub Variables 用）
  PRODUCTS_FILE   商品URLリストのファイル（省略時はこのスクリプトと同じ場所の products.txt）
  NOTIFIED_STATE  通知済み記録ファイルのパス（Mac/launchd 用。省略時は記録しない）
                  指定時は、通知した商品を記録し、以後その商品は確認・通知をスキップする。
                  監視を再開するときは、このファイルから該当商品を消す（またはファイルごと削除）。

使い方:
  python3 check_stock.py                # 在庫確認（在庫ありなら通知）
  python3 check_stock.py --test-notify  # 在庫に関係なくテスト通知を送る
"""

import datetime
import json
import os
import sys
import time
import urllib.parse
import urllib.request

USER_AGENT = "Mozilla/5.0 (stock-watcher)"
TIMEOUT_SEC = 20
INTERVAL_SEC = 2  # 商品ごとのアクセス間隔（相手サイトへの負荷軽減）
JST = datetime.timezone(datetime.timedelta(hours=9))
DEFAULT_PRODUCTS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "products.txt")


def log(message):
    """日時（JST）付きで1行出力する。"""
    now = datetime.datetime.now(JST).strftime("%Y-%m-%d %H:%M:%S")
    print(f"{now} {message}", flush=True)


def warn(message):
    """警告を出力する（GitHub Actions 上では注釈としても出す）。"""
    if os.environ.get("GITHUB_ACTIONS"):
        print(f"::warning::{message}", flush=True)  # GitHub の注釈は行頭必須
    log(f"WARNING {message}")


def load_product_urls():
    """商品URLのリストを読み込む（PRODUCTS 環境変数 → PRODUCTS_FILE の順）。"""
    text = os.environ.get("PRODUCTS")
    if not text:
        path = os.environ.get("PRODUCTS_FILE", DEFAULT_PRODUCTS_FILE)
        with open(path, encoding="utf-8") as f:
            text = f.read()
    urls = []
    for line in text.splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            urls.append(line)
    return urls


def parse_product_url(url):
    """商品ページURLから (在庫JSONのURL, バリアントID または None) を返す。"""
    u = urllib.parse.urlparse(url)
    parts = [p for p in u.path.split("/") if p]
    if len(parts) < 2 or parts[-2] != "products":
        raise ValueError(f"商品ページのURLではありません: {url}")
    json_url = f"{u.scheme}://{u.netloc}/products/{parts[-1]}.js"
    variant = urllib.parse.parse_qs(u.query).get("variant", [None])[0]
    return json_url, (int(variant) if variant else None)


def fetch_product(json_url):
    req = urllib.request.Request(json_url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=TIMEOUT_SEC) as res:
        return json.load(res)


def is_available(product, variant_id):
    """指定バリアント（なければいずれか）が在庫ありか。"""
    variants = product.get("variants", [])
    if variant_id is None:
        return any(v.get("available") for v in variants)
    for v in variants:
        if v.get("id") == variant_id:
            return bool(v.get("available"))
    raise RuntimeError(f"variant {variant_id} が見つかりません")


def notify(title, message, click_url):
    """ntfy に JSON 形式で通知する（日本語タイトルを安全に送るため JSON で送信）。"""
    topic = os.environ.get("NTFY_TOPIC")
    if not topic:
        raise RuntimeError("環境変数 NTFY_TOPIC が設定されていません")
    server = os.environ.get("NTFY_SERVER", "https://ntfy.sh").rstrip("/")
    payload = {
        "topic": topic,
        "title": title,
        "message": message,
        "click": click_url,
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


def load_notified(path):
    if not path or not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def save_notified(path, notified):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(notified, f, ensure_ascii=False, indent=2)
        f.write("\n")


def set_github_output(key, value):
    """GitHub Actions 上で実行されている場合、後続ステップ用の出力を書き出す。"""
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"{key}={value}\n")


def main():
    urls = load_product_urls()

    if "--test-notify" in sys.argv:
        click = urls[0] if urls else "https://ntfy.sh"
        notify("テスト通知", "stock-watcher からのテスト通知です。タップで商品ページを開きます。", click)
        log("テスト通知を送信しました")
        return 0

    state_path = os.environ.get("NOTIFIED_STATE")
    notified = load_notified(state_path)
    any_notified = False

    for i, url in enumerate(urls):
        if url in notified:
            log(f"通知済みのためスキップ: {url}")
            continue
        if i > 0:
            time.sleep(INTERVAL_SEC)
        try:
            json_url, variant_id = parse_product_url(url)
            product = fetch_product(json_url)
            available = is_available(product, variant_id)
        except Exception as e:  # 取得失敗時は通知せずログのみ。他の商品は続行
            warn(f"在庫情報の取得に失敗しました: {url}: {e}")
            continue

        title = product.get("title", url)
        log(f"{title} / available={available}")
        if available:
            notify("在庫復活！", f"{title} が購入可能になりました。タップで商品ページを開きます。", url)
            log(f"通知を送信しました: {title}")
            any_notified = True
            if state_path:
                notified[url] = datetime.datetime.now(JST).isoformat()
                save_notified(state_path, notified)

    set_github_output("in_stock", "true" if any_notified else "false")
    return 0


if __name__ == "__main__":
    sys.exit(main())
