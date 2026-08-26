# api_keys.py - 外部调用 API Key 管理
# ============================================================
# 供 CI/CD 与外部工具调用的持久化鉴权（区别于 UI 登录的内存 token）：
#   - Key 格式: apt_live_<64位hex>，只在创建时明文显示一次
#   - 库内仅存 sha256(key) + 展示前缀（apt_ + 8位），失库不泄 Key
#   - 支持作用域 scopes: mission / report / consult / cve / read
# 命令行用法:
#   python api_keys.py create <name> [--scopes mission,report] [--user admin]
#   python api_keys.py list
#   python api_keys.py delete <id>
#   python api_keys.py enable <id> | disable <id>
# ============================================================
import argparse
import hashlib
import secrets
import sys
from pathlib import Path

import database as db

KEY_PREFIX = "apt_live_"
DISPLAY_PREFIX = "apt_"


def hash_key(token: str) -> str:
    """sha256 摘要（库内存储形态）。"""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def generate_key() -> str:
    """生成完整明文 Key：apt_live_<64位hex>。"""
    return KEY_PREFIX + secrets.token_hex(32)


def display_prefix(token: str) -> str:
    """展示前缀：apt_<8位>（不含密钥段）。"""
    return DISPLAY_PREFIX + token[len(KEY_PREFIX):len(KEY_PREFIX) + 8]


def parse_bearer(authorization: str | None) -> str:
    """从 Authorization Header 提取 Key；无/格式错误返回空串。"""
    if not authorization:
        return ""
    auth = str(authorization).strip()
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return auth


def verify(token: str) -> dict | None:
    """校验明文 Key，成功返回记录 dict（含 id/name/scopes/enabled），失败返回 None。

    校验通过时顺带更新 last_used_at。
    """
    token = (token or "").strip()
    if not token or not token.startswith(KEY_PREFIX):
        return None
    rec = db.get_api_key(hash_key(token))
    if not rec:
        return None
    if not rec.get("enabled"):
        return None
    try:
        db.touch_api_key(rec["id"])
    except Exception:
        pass
    return rec


def create(name: str, scopes: str = "mission", created_by: str = "") -> dict:
    """创建一个 API Key，返回含明文 key 的 dict（明文仅此一次）。"""
    name = (name or "").strip()
    if not name:
        raise ValueError("API Key 名称不能为空")
    token = generate_key()
    key_id = db.create_api_key(
        name, hash_key(token), display_prefix(token), scopes=scopes, created_by=created_by or ""
    )
    return {"id": key_id, "name": name, "key": token, "scopes": scopes,
            "prefix": display_prefix(token)}


def main(argv: list[str] | None = None):
    parser = argparse.ArgumentParser(prog="api_keys", description="AutoPT 外部调用 API Key 管理")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_create = sub.add_parser("create", help="创建 Key（明文只显示一次）")
    p_create.add_argument("name", help="用途标识，如 jenkins-prod")
    p_create.add_argument("--scopes", default="mission",
                          help="作用域逗号分隔: mission/report/consult/cve/read（默认 mission）")
    p_create.add_argument("--user", default="", help="创建人标识")

    sub.add_parser("list", help="列出全部 Key（仅前缀）")

    p_del = sub.add_parser("delete", help="删除 Key")
    p_del.add_argument("id", type=int)

    p_en = sub.add_parser("enable", help="启用 Key")
    p_en.add_argument("id", type=int)

    p_dis = sub.add_parser("disable", help="禁用 Key")
    p_dis.add_argument("id", type=int)

    args = parser.parse_args(argv)
    try:
        if args.cmd == "create":
            rec = create(args.name, args.scopes, args.user)
            print("=" * 60)
            print("  API Key 创建成功（注意：明文只显示这一次，请立即保存）")
            print("=" * 60)
            print(f"  ID      : {rec['id']}")
            print(f"  名称    : {rec['name']}")
            print(f"  作用域  : {rec['scopes']}")
            print(f"  前缀    : {rec['prefix']}")
            print(f"  Key     : {rec['key']}")
            print("=" * 60)
            print("  调用方式: Authorization: Bearer <Key>")
        elif args.cmd == "list":
            keys = db.list_api_keys()
            if not keys:
                print("（无 API Key）")
            for k in keys:
                state = "启用" if k.get("enabled") else "禁用"
                print(f"  #{k['id']}  {k['name']}  scope={k['scopes']}  "
                      f"prefix={k['prefix']}  {state}  最近使用={k.get('last_used_at') or '-'}")
        elif args.cmd == "delete":
            db.delete_api_key(args.id)
            print(f"已删除 API Key #{args.id}")
        elif args.cmd == "enable":
            db.set_api_key_enabled(args.id, True)
            print(f"已启用 API Key #{args.id}")
        elif args.cmd == "disable":
            db.set_api_key_enabled(args.id, False)
            print(f"已禁用 API Key #{args.id}")
    except ValueError as e:
        print(f"错误: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    raise SystemExit(main())