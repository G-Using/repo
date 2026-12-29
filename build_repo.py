#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
越狱源索引生成器 (Cydia / Sileo / Zebra)
把 debs/ 目录下的所有 .deb 扫描成 Packages / Packages.gz / Packages.bz2 / Release。
纯 Python，无需 dpkg。支持 control.tar.{gz,xz,zst}。
用法:  python build_repo.py
"""
import os, io, gzip, bz2, hashlib, shutil, tarfile, time, email.utils, sys, json, re
import urllib.request

REPO_ROOT = os.path.dirname(os.path.abspath(__file__))
DEBS_DIR = os.path.join(REPO_ROOT, "debs")

# ===================== 改成你自己的 =====================
REPO_NAME = "光A`guang"
REPO_ORIGIN = "光A`guang"
REPO_DESCRIPTION = "A`guang 自用的 tweak / 插件源"
REPO_SUITE = "stable"
REPO_CODENAME = "ios"
REPO_COMPONENTS = "main"
REPO_ARCHS = "iphoneos-arm iphoneos-arm64 iphoneos-arm64e"
# 源在 Sileo 里显示的头像（留空字符串则不写 Icon 字段，Sileo 会回退到根目录的 icon.png）
REPO_ICON = "https://g-using.github.io/repo/icon.png"
# 源的根地址，用来拼每个包图标的绝对 URL（必须以 / 结尾）
REPO_BASE_URL = "https://g-using.github.io/repo/"
# 按包图标目录：把 <Package>.png 放进它，就会自动写进那条包的 Icon: 字段。
# 例如 icons/com.huayuarc.snapper3.urlstamp.png -> 该包 stanza 里出现一行 Icon:
# 留空字符串 "" 则不启用这个功能。
REPO_ICONS_DIR = "icons"
# 按包改写分类：索引层面覆盖 Section 字段，不动 deb 本身。
# 用途：把别的源搬来的基础设施包归到自己的分类下，在 Sileo / Zebra 里显示成一个目录。
# 留空字典 {} 则不启用。
SECTION_OVERRIDES = {
    "ellekit":              "越狱必装五个插件",
    "preferenceloader":     "越狱必装五个插件",
    "com.opa334.altlist":   "越狱必装五个插件",
    "com.opa334.libsandy":  "越狱必装五个插件",
    "com.opa334.ccsupport": "越狱必装五个插件",
    # 自家包统一归到「我的出品」（control 里写着 Tweaks 的老包也拉回来）
    "com.gusing.ivglassplayer":        "G-Using-Tweaks",
    "com.gusing.ivglassplayer.arm64e": "G-Using-Tweaks",
    "com.gusing.tgsaveanywhere":       "G-Using-Tweaks",
    "com.gusing.tgsaveanywhere.rootful": "G-Using-Tweaks",
    "com.g-using.volumeglass":         "G-Using-Tweaks",
}
# 搬来的包，其 deb 内control 自带icon: 字段指向别人的源。
# 这里配 "<Package>": "<icons/ 下的实际文件名>"，重建索引时改写成自己域名的副本，
# 不依赖第三方源存活。键不存在于 icons/ 时按原样保留外链。
ICON_REWRITES = {
    "cn.llld.biaoji":       "cn.llld.biaoji.png",
    "com.bvn.copyvault.rl": "com.bvn.copyvault.rl.png",
}
# 分类显示名 + 排序（索引层面改 Section 文案，不动 deb）。
# 原理：Sileo 的分类列表按分类名的码点排序（CategoryViewController: str1.compare(str2)），
# 所以顺序只能靠名字前缀来定。①②③… 的码点都小于汉字，天然排在最前面。
# 左边 = deb control 里的原始 Section，右边 = Sileo 里看到的名字。
SECTION_DISPLAY = {
    "越狱必装五个插件":   "① 越狱必备",
    "G-Using-Tweaks":    "② 我的出品",
    "系统增强":           "③ 系统增强",
    "控制中心":           "④ 控制中心",
    "灵动岛":             "⑤ 灵动岛",
    "分屏插件":           "⑥ 分屏多任务",
    "微信插件":           "⑦ 微信增强",
    "录屏轨迹":           "⑧ 触摸录屏",
    "滑雪板":             "⑨ 主题美化",
    "Axs-Tweaks":        "⑩ Axs 精选",
    "破解插件":           "⑪ 破解解锁",
    "Tweaks":            "⑫ 其他插件",
    "插件":               "⑫ 其他插件",
    "应用程序":           "⑬ 应用与工具",
    "Applications":      "⑬ 应用与工具",
    "Utilities":         "⑬ 应用与工具",
    "Terminal Support":  "⑬ 应用与工具",
}
# 包详情页的富文本介绍：depictions/<Package>/index.json 存在，就自动在这条包上写
# Depiction: 字段（Sileo 原生 depiction，支持标题 / Markdown / 截图表 / 按钮）。
# 同样是索引层注入，deb 本体不动。
DEPICTIONS_DIR = "depictions"
# 第三方 depiction 本地化：包页还没本地介绍页时，把上游 js.json 抓下来、
# 去掉「分享频道 / 交流群组」这类引流按钮，存成 depictions/<Package>/index.json。
# 抓取范围由 DEPICTION_LOCALIZE_HOSTS 控制（留空 = 所有第三方域名都清理），
# 抓过的结果记在缓存里避免每轮重复请求。想临时关掉：环境变量 NO_DEPICTION_FETCH=1。
DEPICTION_LOCALIZE_HOSTS = ()
DEPICTION_STRIP_TEXTS = ("分享频道", "交流群组", "交流群", "群组", "频道")
DEPICTION_FETCH_CACHE = "depictions/_fetch_cache.json"
# 包详情页顶部大图：headers/<Package>.jpg 存在，就自动写 header: 字段
# （Sileo 会在包页顶部铺一张 200pt 高的横幅）。
HEADERS_DIR = "headers"
# 自动介绍页：没有 depictions/<Package>/index.json 的包，按 control + descriptions.json
# 现场生成一套（插件信息 / 简介 / 主要功能 / 使用说明 / 软件源），
# 保证源里每个插件都有详细介绍页，不再出现「只有一行描述」的裸页。
# descriptions.json 里人工写的文案优先级最高；没写的就按原有描述自动成文。
AUTO_DEPICTION = True
DESCRIPTIONS_FILE = "descriptions.json"
# 自动生成过的介绍页清单（存在这个文件里的包，重建时会按最新文案刷新）。
# 手工写的 / 从上游本地化来的介绍页不在清单里，永远不被覆盖。
AUTO_REGISTRY = "_auto.json"
# =======================================================

# 可视化配置：仓库根目录的 _manager.json（由「源管理器.app」写入）。
# 结构：
#   {
#     "version": 1,
#     "sections": [ {"id":"s1","label":"越狱必备"}, ... ],   // 顺序即显示顺序
#     "packages": { "包ID": "s1", ... },                     // 每个包归哪个分组
#     "banners":  [ {"file":"banners/b1.jpg","title":"...","package":"包ID"}, ... ]
#   }
# 它一旦存在，就覆盖上面的 SECTION_OVERRIDES / SECTION_DISPLAY：
# 分组名自动加 ①②③ 前缀（顺序由 sections 数组决定），banner 列表用来生成
# sileo-featured.json。没这个文件时仍按老逻辑跑，行为不变。
MANAGER_FILE = "_manager.json"

# 索引层自定义信息（由「源管理器.app」写入）：按包覆盖 Name / Author / Description / Icon。
# 结构：{ "version": 1, "packages": { "<Package>": { "name": "...", "author": "...",
#         "description": "...", "icon": "icons/<id>.custom.png", "iconVersion": 123 } } }
# 只改索引和本地介绍页，deb 本体与校验和都不动。
OVERRIDES_FILE = "_overrides.json"

def _circled(n):
    # ①..⑳，超出 20 个退回 "21 " 这种两位数字前缀（码点同样小于汉字）
    if 1 <= n <= 20:
        return chr(0x245F + n)
    return f"{n:02d}"

def load_manager():
    path = os.path.join(REPO_ROOT, MANAGER_FILE)
    if not os.path.isfile(path):
        return None
    with open(path, "rb") as f:
        cfg = json.loads(f.read().decode("utf-8"))
    return cfg

MGR = load_manager()
MGR_SECTION_NAME = {}   # section id -> 显示名
MGR_PKG_SECTION = {}    # 包ID -> 显示名
MGR_BANNERS = []
if MGR:
    for i, sec in enumerate(MGR.get("sections", [])):
        sid = sec.get("id") or f"s{i+1}"
        label = (sec.get("label") or "").strip() or "未命名分组"
        MGR_SECTION_NAME[sid] = _circled(i + 1) + " " + label
    for pkg, sid in (MGR.get("packages") or {}).items():
        name = MGR_SECTION_NAME.get(sid)
        if name:
            MGR_PKG_SECTION[pkg] = name
    MGR_BANNERS = MGR.get("banners") or []
    print(f"[manager] {MANAGER_FILE}: {len(MGR_SECTION_NAME)} 个分组 / "
          f"{len(MGR_PKG_SECTION)} 个包已分配 / {len(MGR_BANNERS)} 张 banner")


def _load_overrides():
    path = os.path.join(REPO_ROOT, OVERRIDES_FILE)
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            d = json.load(f)
        pk = d.get("packages") if isinstance(d, dict) else None
        return pk if isinstance(pk, dict) else {}
    except Exception as e:
        print("[覆盖] %s 解析失败，忽略: %s" % (OVERRIDES_FILE, e))
        return {}


OVERRIDES = _load_overrides()
if OVERRIDES:
    print("[覆盖] %s: %d 个包有自定义名称/作者/介绍/图标" % (OVERRIDES_FILE, len(OVERRIDES)))


def _override(pkg_id):
    ov = OVERRIDES.get(pkg_id) or {}
    return ov if isinstance(ov, dict) else {}


def _set_field(fields, order, key, value):
    """大小写不敏感地替换一个 control 字段，保留规范字段名。"""
    for k in [k for k in list(fields) if k.lower() == key.lower() and k != key]:
        fields.pop(k, None)
        while k in order:
            order.remove(k)
    fields[key] = value
    if key not in order:
        order.append(key)


def _apply_override_fields(fields, order, ov):
    name = (ov.get("name") or "").strip()
    if name:
        _set_field(fields, order, "Name", name)
    author = (ov.get("author") or "").strip()
    if author:
        _set_field(fields, order, "Author", author)
        _set_field(fields, order, "Maintainer", author)
    desc = (ov.get("description") or "").strip()
    if desc:
        _set_field(fields, order, "Description", desc)
    # 自定义显示版本号：只改索引里的 Version 字段，deb 文件本体与校验和不动
    version = (ov.get("version") or "").strip()
    if version:
        _set_field(fields, order, "Version", version)

# =======================================================


def parse_ar(data):
    if data[:8] != b"!<arch>\n":
        raise ValueError("不是有效的 .deb (ar 头不对)")
    members = {}
    off = 8
    n = len(data)
    while off + 60 <= n:
        h = data[off:off + 60]
        name = h[0:16].decode("ascii", "replace").rstrip()
        if name.endswith("/"):
            name = name[:-1]
        try:
            size = int((h[48:58].decode("ascii", "replace") or "0").strip() or "0")
        except ValueError:
            size = 0
        off += 60
        body = data[off:off + size]
        off += size
        if size % 2 == 1:
            off += 1
        if name in ("", "/", "//"):
            continue
        members[name] = body
    return members


def open_tar(raw, ext):
    bio = io.BytesIO(raw)
    if ext.endswith(".gz"):
        return tarfile.open(fileobj=bio, mode="r:gz")
    if ext.endswith(".xz"):
        return tarfile.open(fileobj=bio, mode="r:xz")
    if ext.endswith(".zst"):
        try:
            import zstandard
        except ImportError:
            raise RuntimeError("control.tar.zst 需要先在运行环境装 zstandard: pip install zstandard")
        decompressed = zstandard.ZstdDecompressor().decompress(io.BytesIO(raw).read())
        return tarfile.open(fileobj=io.BytesIO(decompressed), mode="r:")
    return tarfile.open(fileobj=bio, mode="r:*")


def read_control(deb_path):
    with open(deb_path, "rb") as f:
        data = f.read()
    members = parse_ar(data)
    ctrl_name = None
    for name in members:
        if name.startswith("control.tar"):
            ctrl_name = name
            break
    if ctrl_name is None:
        raise ValueError("deb 里没有 control.tar*: " + os.path.basename(deb_path))
    raw = members[ctrl_name]
    control_text = None
    with open_tar(raw, ctrl_name) as tar:
        for m in tar.getmembers():
            base = os.path.basename(m.name)
            if base == "control":
                cf = tar.extractfile(m)
                if cf:
                    control_text = cf.read().decode("utf-8", "replace")
                    break
    if control_text is None:
        raise ValueError("control.tar 里找不到 control 文件: " + os.path.basename(deb_path))
    return control_text


def parse_stanza(text):
    fields = {}
    order = []
    cur = None
    for line in text.split("\n"):
        if line == "":
            continue
        if line[0] in (" ", "\t"):
            if cur is not None:
                fields[cur] += "\n" + line.strip()
            continue
        if ":" in line:
            k, v = line.split(":", 1)
            k = k.strip()
            v = v.strip()
            if k not in fields:
                order.append(k)
            fields[k] = v
            cur = k
    return fields, order


# ---------------- 第三方 depiction 本地化（去掉引流按钮） ----------------
# 有些搬来的包，control 里的 Sileodepiction 指向别人的源，那页里塞着
# 「✈分享频道 / ✈交流群组」两个大按钮。这里把 JSON 抓成本地副本，只摘掉这类按钮，
# 其余内容（介绍、截图、详情表）原样保留，然后把字段改指到本源的 depictions/ 目录。

def _depiction_strip(node, removed):
    if isinstance(node, list):
        out = []
        for v in node:
            if isinstance(v, dict) and "Button" in str(v.get("class") or ""):
                text = str(v.get("text") or v.get("title") or "").strip()
                if any(p in text for p in DEPICTION_STRIP_TEXTS):
                    removed.append(text.strip(" ✈➤»→"))
                    continue
            out.append(_depiction_strip(v, removed))
        return out
    if isinstance(node, dict):
        return {k: _depiction_strip(v, removed) for k, v in node.items()}
    return node


def _load_depiction_cache():
    try:
        with open(os.path.join(REPO_ROOT, DEPICTION_FETCH_CACHE), "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _save_depiction_cache(cache):
    try:
        p = os.path.join(REPO_ROOT, DEPICTION_FETCH_CACHE)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            json.dump(cache, f, ensure_ascii=False, indent=2, sort_keys=True)
            f.write("\n")
    except Exception as e:
        print("      [介绍页] 写缓存失败:", e)


_DEPICTION_CACHE = None


def localize_depiction(pkg_id, url):
    """抓上游 depiction -> 去掉引流按钮 -> 写本地（depictions/<pkg>/index.json）。

    返回：
      "ok"   本地副本已就绪（调用方据此把 SileoDepiction 改指本源）
      "dead" 上游 404/410，这个介绍页在对方源里也已经不存在（调用方据此删掉字段，别留死链）
      "fail" 网络抖动 / 解析失败 / 不在白名单（保留上游原字段，不误删）
    """
    global _DEPICTION_CACHE
    if not pkg_id or not url or not url.startswith("http"):
        return "fail"
    if not DEPICTIONS_DIR or os.environ.get("NO_DEPICTION_FETCH"):
        return "fail"
    host = url.split("//", 1)[-1].split("/", 1)[0].lower()
    if DEPICTION_LOCALIZE_HOSTS and not any(
        host == h or host.endswith("." + h) for h in DEPICTION_LOCALIZE_HOSTS
    ):
        return "fail"
    if _DEPICTION_CACHE is None:
        _DEPICTION_CACHE = _load_depiction_cache()
    cached = _DEPICTION_CACHE.get(url)
    if cached == "dead":
        return "dead"     # 上次已确认上游没有这页，不必每轮再探
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (repo-index-builder)"})
        raw = urllib.request.urlopen(req, timeout=12).read()
    except Exception as e:
        if getattr(e, "code", None) in (404, 410):
            _DEPICTION_CACHE[url] = "dead"
            _save_depiction_cache(_DEPICTION_CACHE)
            print("      [介绍页] 上游已失效", pkg_id, "->", url)
            return "dead"
        # 超时 / DNS / 5xx 这类是临时故障，不记死，下轮再试
        print("      [介绍页] 抓取失败", pkg_id, "->", e)
        return "fail"
    try:
        doc = json.loads(raw.decode("utf-8"))
    except Exception as e:
        # 不是 JSON：多半是老式网页 depiction。有些包 control 里直接指向源的首页，
        # 那页上就挂着「分享频道 / 交流群组」入口——这种情况按引流页处理，去掉字段。
        text = raw.decode("utf-8", "replace")
        if any(p in text for p in DEPICTION_STRIP_TEXTS):
            _DEPICTION_CACHE[url] = "dead"
            _save_depiction_cache(_DEPICTION_CACHE)
            print("      [介绍页] 网页版引流页，去掉字段", pkg_id, "->", url)
            return "dead"
        print("      [介绍页] 不是 JSON，保留原样", pkg_id, "->", type(e).__name__)
        return "fail"
    removed = []
    doc = _depiction_strip(doc, removed)
    try:
        out_dir = os.path.join(REPO_ROOT, DEPICTIONS_DIR, pkg_id)
        os.makedirs(out_dir, exist_ok=True)
        with open(os.path.join(out_dir, "index.json"), "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False, indent=2)
            f.write("\n")
    except Exception as e:
        print("      [介绍页] 写入失败", pkg_id, "->", e)
        return "fail"
    _DEPICTION_CACHE[url] = "ok"
    _save_depiction_cache(_DEPICTION_CACHE)
    if removed:
        print("      [介绍页] 本地化", pkg_id, "去掉按钮:", " / ".join(removed))
    else:
        print("      [介绍页] 本地化", pkg_id)
    return "ok"


# 文件名里允许保留的字符：
#   - 普通可打印 ASCII（字母 / 数字 / 标点 / 空格）
#   - 中文等 Unicode（ord >= 128）
# 只剔除会破坏 URL / 索引的字符：控制字符、路径分隔符，以及 URL 里具有特殊含义的字符。
_UNSAFE = set('/\\<>:"|?*%#')

def _is_safe_char(c):
    if ord(c) < 32 or ord(c) == 127:   # 控制字符（含 \r \n \t）-> 污染 URL(%0D) 与索引
        return False
    if c in _UNSAFE:                    # 路径分隔符 / URL 特殊字符
        return False
    return True

def sanitize_deb_name(name):
    # 保留中文等 Unicode，只剔除控制字符 / 路径分隔符 / URL 特殊字符。
    # 中文名可正常保留：Sileo / Zebra 下载时会自动对文件路径做百分号编码，
    # 中文 URL 能正常拉取；但 \r 这类控制字符会让 Filename 带上 %0D 导致 404。
    base = "".join(c for c in name if _is_safe_char(c))
    base = base.strip()                 # 去掉首尾空白（网页 / 拖拽上传常带空格）
    if not base.lower().endswith(".deb"):
        base = base + ".deb"
    if len(base) <= 4:                  # 只剩 ".deb"
        base = "package.deb"
    return base


def rename_dirty_debs(debs_dir):
    # 把 debs/ 里含控制字符 / 路径分隔符 / URL 特殊字符的 .deb 自动规范成安全名，
    # 中文等 Unicode 文件名【保留不动】。返回 [(旧名, 新名)]。
    renamed = []
    existing = set(os.listdir(debs_dir))
    n = 0
    for f in list(existing):
        if not f.lower().endswith(".deb"):
            continue
        if all(_is_safe_char(c) for c in f):
            continue  # 已是安全名（含中文也 OK）
        new = sanitize_deb_name(f)
        while new in existing or new == f:
            n += 1
            stem = new[:-4] if new.lower().endswith(".deb") else new
            new = f"{stem}_{n}.deb"
        os.rename(os.path.join(debs_dir, f), os.path.join(debs_dir, new))
        existing.add(new)
        renamed.append((f, new))
    return renamed


HOME_STAT_RE = re.compile(r'(data-repo-stat="(?:packages|sections)"[^>]*>)([^<]*)(?=<)')


def refresh_home_stats(stanzas):
    """把源主页（index.html）里「收录插件 / 分类」的数字更新成当前索引的真实值。

    HTML 里写成 <span data-repo-stat="packages">510</span>，这里只替换标签中间
    的数字，别的字节一个都不动；数字没变就不写盘（保持构建可复现）。
    """
    path = os.path.join(REPO_ROOT, "index.html")
    if not os.path.isfile(path):
        return False
    counts = {
        "packages": len({(f.get("Package") or "").strip() for f, _ in stanzas
                         if (f.get("Package") or "").strip()}),
        "sections": len({(f.get("Section") or "").strip() for f, _ in stanzas
                         if (f.get("Section") or "").strip()}),
    }

    def sub(m):
        key = "packages" if 'stat="packages"' in m.group(1) else "sections"
        return m.group(1) + str(counts[key])

    try:
        old = open(path, "r", encoding="utf-8").read()
    except Exception:
        return False
    new = HOME_STAT_RE.sub(sub, old)
    if new == old:
        return False
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(new)
    print(f"  [主页] 更新统计：{counts['packages']} 个插件 / {counts['sections']} 个分类")
    return True


def check_release():
    """校验 Release 里记录的 MD5/SHA1/SHA256 与磁盘上的 Packages* 文件一致。
    不一致说明索引被半途改坏（常见于 git 冲突后只解了一半），必须报错。
    用法: python build_repo.py --check
    """
    rel_path = os.path.join(REPO_ROOT, "Release")
    if not os.path.exists(rel_path):
        print("!! 没有 Release 文件")
        return False
    text = open(rel_path, "rb").read().decode("utf-8", "replace")

    # 解析 Release 里的三组校验块
    recorded = {"MD5Sum": {}, "SHA1": {}, "SHA256": {}}
    section = None
    for line in text.split("\n"):
        if line.startswith("MD5Sum:"):
            section = "MD5Sum"; continue
        if line.startswith("SHA1:"):
            section = "SHA1"; continue
        if line.startswith("SHA256:"):
            section = "SHA256"; continue
        if section and line.startswith(" "):
            parts = line.split()
            if len(parts) == 3:
                recorded[section][parts[2]] = (parts[0], int(parts[1]))

    hashers = {"MD5Sum": hashlib.md5, "SHA1": hashlib.sha1, "SHA256": hashlib.sha256}
    ok = True
    for algo, hfun in hashers.items():
        for fn in ("Packages", "Packages.gz", "Packages.bz2"):
            p = os.path.join(REPO_ROOT, fn)
            if not os.path.exists(p):
                continue
            if fn not in recorded[algo]:
                print(f"  [缺失] Release 的 {algo} 里没有 {fn}")
                ok = False
                continue
            digest, size = recorded[algo][fn]
            blob = open(p, "rb").read()
            real = hfun(blob).hexdigest()
            if real != digest:
                print(f"  [不符] {algo} {fn}: Release 记 {digest[:12]}… 实际 {real[:12]}…")
                ok = False
            elif len(blob) != size:
                print(f"  [不符] {algo} {fn}: Release 记 {size} 字节 实际 {len(blob)} 字节")
                ok = False
            else:
                print(f"  [OK] {algo} {fn}")

    # 反向检查：磁盘上存在但 Release 没记录的索引文件
    for fn in ("Packages", "Packages.gz", "Packages.bz2"):
        if os.path.exists(os.path.join(REPO_ROOT, fn)) and fn not in recorded["MD5Sum"]:
            print(f"  [多余] {fn} 存在但 Release 未记录")
            ok = False

    print("Release 校验通过。" if ok else "!! Release 校验不通过")
    return ok


import re

ARCH_TEXT = {
    "iphoneos-arm64": "iphoneos-arm64（无根 / rootless 越狱）",
    "iphoneos-arm64e": "iphoneos-arm64e（隐根 RootHide 专用）",
    "iphoneos-arm": "iphoneos-arm（传统有根 / rootful 越狱）",
    "all": "全架构（all）",
}

# 按分类补一条「怎么用」的提示，避免自动生成的介绍页只有一句空话。
# <Name> 会被替换成该包的显示名。
SECTION_HINTS = {
    "① 越狱必备": "这是越狱环境的基础组件，**不要卸载**——卸载后所有依赖它的插件会一起失效。",
    "② 我的出品": "",
    "③ 系统增强": "全局注入型插件，主要作用于 SpringBoard / 系统 App，装完注销一次生效。",
    "④ 控制中心": "这类插件分两种用法：能在「设置 → 控制中心」模块列表里加进去，就加模块后点名称右侧的 ⓘ 调参数；"
                  "纯美化型的装完注销即可，不需要额外开关。",
    "⑤ 灵动岛": "需要**自带灵动岛**的机型（iPhone 14 Pro 及以上 / 15 / 16 全系）；"
               "非灵动岛机型只有部分插件支持强开。",
    "⑥ 分屏多任务": "装完从屏幕边缘滑出、或在 App 内按描述里的手势 / 控制中心按钮触发分屏。",
    "⑦ 微信增强": "只注入微信（com.tencent.xin），装完**从后台划掉微信再重新打开**才生效。"
                 "微信更新大版本后插件常会失效，等作者适配。",
    "⑧ 触摸录屏": "录屏 / 触摸反馈类插件，装完直接录屏就能看到效果。",
    "⑨ 主题美化": "美化类插件，装完注销生效；部分素材需要配合 SnowBoard 一类的主题引擎使用。",
    "⑩ Axs 精选": "",
    "⑪ 破解解锁": "用法：先在 App Store 装好官方 App 并登录，再装本包。App 更新到大版本后插件可能失效，等作者更新。",
    "⑫ 其他插件": "",
    "⑬ 应用与工具": "独立 App / 工具类插件，装完直接在桌面或多任务里打开使用。",
    "⑭ 破解插件": "用法：先装官方 App 并登录，再装本包。App 更新后可能失效。",
}


def load_descriptions():
    """读 descriptions.json —— 人工撰写的包介绍（键 = Package 名）。"""
    path = os.path.join(REPO_ROOT, DESCRIPTIONS_FILE)
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict):
            d.pop("__comment", None)
            return d
    except Exception as e:
        print("[介绍] descriptions.json 解析失败，忽略:", e)
    return {}


CURATED_DESC = load_descriptions()
if CURATED_DESC:
    print(f"[介绍] {DESCRIPTIONS_FILE}: {len(CURATED_DESC)} 个包有人工文案")


def _clauses(text):
    parts = re.split(r"[、，,：:；;。！!？?]", text)
    return [p.strip(" 　-*·") for p in parts if p.strip(" 　-*·")]


def _auto_content(desc, name):
    """把 control 里那段描述整理成「一段简介 + 若干功能点」，只拆不编。"""
    lines = [ln.strip(" -·*\t") for ln in desc.split("\n") if ln.strip(" -·*\t")]
    if not lines:
        return "", []
    feats = []
    if len(lines) > 1:
        intro = lines[0].rstrip("。.")
        feats.extend(lines[1:])
        text = intro
        if len(_clauses(text)) < 3:
            head = intro.rstrip("。. ")
            if head and head[-1] not in "。.！!？?":
                head += "。"
            return head, [f.rstrip("。.") for f in feats][:6]
    else:
        text = lines[0]

    sents = [s.strip() for s in re.split(r"[。！!？?；;]", text) if s.strip()]
    if len(sents) > 1:
        intro = sents[0]
        feats.extend(sents[1:])
    else:
        cl = _clauses(text)
        if len(cl) >= 3:
            head = cl[0]
            intro = (name + "：" + head) if (name and len(head) < 26) else head
            feats.extend(cl[1:])
        else:
            intro = text
    total = len(feats)
    feats = [f.rstrip("。. ") for f in feats if len(f) >= 4]
    if total > 6 and len(feats) > 6:
        feats = feats[:6] + [f"……共 {total} 项功能，详见上方描述"]
    feats = [(f[:110] + "…") if len(f) > 110 else f for f in feats]
    intro = intro.rstrip("。. ")
    if intro and intro[-1] not in "。.！!？?":
        intro += "。"
    return intro, feats[:7]


def _usage_md(fields, name):
    arch = (fields.get("Architecture") or "").strip()
    arch_txt = ARCH_TEXT.get(arch, arch or "未知")
    name = name or fields.get("Package") or "插件"
    lines = [
        "- 在 Sileo 里点「获取 → 确认」安装，装完即生效，不需要重启设备；"
        "如果界面没有任何变化，注销一次（respring）再看效果。",
    ]
    hint = SECTION_HINTS.get((fields.get("Section") or "").strip(), "")
    if hint:
        lines.append("- " + hint.replace("<Name>", name))
    lines.append(f"- 适用架构：**{arch_txt}**。架构不匹配的包装不上，或者装上也不加载。")
    lines.append("- 不想要了直接在 Sileo 里卸载即可，不会留下设置项。")
    return "\n".join(lines)


def _pkg_content(pkg_id, fields):
    ov = _override(pkg_id)
    ov_desc = (ov.get("description") or "").strip()
    # 自定义了详情介绍就完全按它来写，不再被 descriptions.json 里的人工旧文案盖掉
    cur = {} if ov_desc else (CURATED_DESC.get(pkg_id) or {})
    desc = (fields.get("Description") or "").strip()
    if ov_desc:
        # 自定义介绍原样展示，不按标点拆成简介+功能点，免得改写字句
        intro, feats = ov_desc, []
    else:
        auto_intro, auto_feats = _auto_content(desc, fields.get("Name"))
        intro = (cur.get("intro") or "").strip() or auto_intro
        feats = cur.get("features")
        if feats is None:
            feats = auto_feats
    sections = [[str(t), str(md)] for t, md in (cur.get("sections") or [])]
    has_usage = any(any(w in t for w in ("使用", "安装", "设置")) for t, _ in sections)
    if not has_usage:
        sections.append(["安装与使用", _usage_md(fields, fields.get("Name"))])
    notes = (cur.get("notes") or "").strip()
    return intro, [f for f in feats if str(f).strip()], sections, notes


def build_depiction_doc(pkg_id, fields):
    intro, feats, sections, notes = _pkg_content(pkg_id, fields)
    info, source = _detail_blocks(fields)
    views = list(info)
    views.append({"class": "DepictionSeparatorView"})
    if intro:
        views.append({"class": "DepictionMarkdownView", "useSpacing": True, "markdown": intro})
    if feats:
        views.append({"class": "DepictionSeparatorView"})
        views.append({"class": "DepictionHeaderView", "title": "主要功能"})
        views.append({
            "class": "DepictionMarkdownView", "useSpacing": True,
            "markdown": "\n".join("- " + f for f in feats),
        })
    for title, md in sections:
        if not md.strip():
            continue
        views.append({"class": "DepictionHeaderView", "title": title})
        views.append({"class": "DepictionMarkdownView", "useSpacing": True, "markdown": md})
    if notes:
        views.append({"class": "DepictionSeparatorView"})
        views.append({"class": "DepictionHeaderView", "title": "提示"})
        views.append({"class": "DepictionMarkdownView", "useSpacing": True, "markdown": notes})
    # 源主页入口统一交给下面「软件源」块里的「访问软件源主页」按钮。
    # 这里再放一行「访问我的源主页」会和它重复，Sileo 页面上看起来像两个一样的入口。
    views.extend(source)
    return {
        "class": "DepictionTabView",
        "minVersion": "0.1",
        "tabs": [{"tabname": "介绍", "class": "DepictionStackView", "views": views}],
    }


_AUTO_SET = None


def _auto_registry_path():
    return os.path.join(REPO_ROOT, DEPICTIONS_DIR, AUTO_REGISTRY)


def _load_auto_registry():
    global _AUTO_SET
    if _AUTO_SET is None:
        try:
            with open(_auto_registry_path(), "r", encoding="utf-8") as f:
                d = json.load(f)
            _AUTO_SET = set(d.get("packages") or [])
        except Exception:
            _AUTO_SET = set()
    return _AUTO_SET


def save_auto_registry(live_pkgs=None):
    """把自动生成清单写回磁盘（排序 + 只写变化，保证构建可复现）。"""
    s = _load_auto_registry()
    if live_pkgs is not None:
        s &= set(live_pkgs)      # 包已经不在源里了，清单里也去掉
    payload = (json.dumps({"packages": sorted(s)}, ensure_ascii=False,
                          indent=2, sort_keys=True) + "\n").encode("utf-8")
    path = _auto_registry_path()
    old = open(path, "rb").read() if os.path.exists(path) else b""
    if payload == old:
        return False
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(payload)
    return True


def ensure_depiction(depo_path, pkg_id, fields):
    """没有本地介绍页就生成一个；自己生成的则按最新文案刷新。

    手工写的 / 从上游本地化来的介绍页不在 _auto.json 清单里，永不被覆盖。
    """
    reg = _load_auto_registry()
    exists = os.path.isfile(depo_path)
    if exists and pkg_id not in reg:
        return False
    doc = build_depiction_doc(pkg_id, fields)
    new = (json.dumps(doc, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    if exists and open(depo_path, "rb").read() == new:
        reg.add(pkg_id)
        return False
    os.makedirs(os.path.dirname(depo_path), exist_ok=True)
    with open(depo_path, "wb") as f:
        f.write(new)
    reg.add(pkg_id)
    print("      [介绍页] " + ("已刷新" if exists else "自动生成") + ": " + pkg_id)
    return True


def main():
    if not os.path.isdir(DEBS_DIR):
        os.makedirs(DEBS_DIR)
    # 先规范文件名：只把含控制字符 / 路径分隔符 / URL 特殊字符的 .deb 改名，
    # 中文等 Unicode 文件名原样保留（客户端下载时会自动编码）。
    renamed = rename_dirty_debs(DEBS_DIR)
    for old, new in renamed:
        print(f"  [改名] {old} -> {new}")
    debs = sorted(
        os.path.join(DEBS_DIR, f)
        for f in os.listdir(DEBS_DIR)
        if f.endswith(".deb")
    )
    stanzas = []
    for deb in debs:
        fn = os.path.basename(deb)
        rel = "debs/" + fn
        size = os.path.getsize(deb)
        with open(deb, "rb") as f:
            blob = f.read()
        md5 = hashlib.md5(blob).hexdigest()
        sha1 = hashlib.sha1(blob).hexdigest()
        sha256 = hashlib.sha256(blob).hexdigest()
        try:
            ctrl = read_control(deb)
        except Exception as e:
            print("  [跳过] 无法解析 control:", fn, "->", e)
            continue
        fields, order = parse_stanza(ctrl)
        fields["Filename"] = rel
        fields["Size"] = str(size)
        fields["MD5sum"] = md5
        fields["SHA1"] = sha1
        fields["SHA256"] = sha256
        for k in ("Filename", "Size", "MD5sum", "SHA1", "SHA256"):
            if k not in order:
                order.append(k)
        if "Package" not in fields or "Version" not in fields:
            print("  [跳过] 缺 Package/Version:", fn)
            continue
        # 按包图标：icons/<Package>.png 存在就写进这条 stanza 的 Icon: 字段。
        # Sileo / Zebra 会用它在包列表和详情页显示图标。
        pkg_id = fields.get("Package", "").strip()
        ov = _override(pkg_id)
        if ov:
            _apply_override_fields(fields, order, ov)
        if REPO_ICONS_DIR and pkg_id:
            icon_path = os.path.join(REPO_ROOT, REPO_ICONS_DIR, pkg_id + ".png")
            rewritten = None
            ov_icon = (ov.get("icon") or "").strip().lstrip("/")
            if ov_icon:
                # 自定义图标优先；带 ?v= 版本号，避免 Sileo 缓存旧图标
                rewritten = REPO_BASE_URL + ov_icon
                if ov.get("iconVersion"):
                    rewritten += "?v=%s" % ov["iconVersion"]
            elif os.path.isfile(icon_path):
                rewritten = REPO_BASE_URL + REPO_ICONS_DIR + "/" + pkg_id + ".png"
            elif pkg_id in ICON_REWRITES:
                # 搬来的包自带外链图标（指向别人的源），改写成本源已缓存的副本。
                # 这样不依赖第三方源存活，也避免它改名/下架后整批包显示不出图标。
                rewritten = REPO_BASE_URL + REPO_ICONS_DIR + "/" + ICON_REWRITES[pkg_id]
            if rewritten:
                # 字段名在 APT 里大小写不敏感，源里混用 icon: / Icon: 会被客户端随机读到。
                # 写入前把所有大小写变体删掉，只留一个规范的大写 Icon:。
                for k in [k for k in fields if k.lower() == "icon"]:
                    fields.pop(k)
                    if k in order:
                        order.remove(k)
                fields["Icon"] = rewritten
                order.append("Icon")
                print("      [图标]", pkg_id, "->", rewritten)
        # 按包改写分类：SECTION_OVERRIDES 里配了的包，Section 换成自定义名字。
        # 这是索引层面覆盖，deb 本身没动（用户装到的仍是官方原包）。
        if pkg_id and pkg_id in SECTION_OVERRIDES:
            new_sec = SECTION_OVERRIDES[pkg_id]
            old_sec = fields.get("Section", "")
            fields["Section"] = new_sec
            if "Section" not in order:
                order.append("Section")
            print("      [分类]", pkg_id, ":", old_sec, "->", new_sec)
        # 分类显示名 + 排序前缀（在逐包覆盖之后再套一层，两者可叠加）
        raw_sec = fields.get("Section", "").strip()
        if raw_sec and raw_sec in SECTION_DISPLAY:
            shown = SECTION_DISPLAY[raw_sec]
            if shown != raw_sec:
                fields["Section"] = shown
                if "Section" not in order:
                    order.append("Section")
        # 可视化配置优先：_manager.json 里给这个包分了组，就按它来
        if pkg_id and pkg_id in MGR_PKG_SECTION:
            want = MGR_PKG_SECTION[pkg_id]
            if fields.get("Section", "") != want:
                fields["Section"] = want
                if "Section" not in order:
                    order.append("Section")
        # 包页富文本介绍：depictions/<Package>/index.json -> SileoDepiction: 字段
        # 注意字段名：Sileo 2.x 里 depiction(小写) 会被当成「旧版 WebView depiction」，
        # 只有 sileodepiction / SileoDepiction 才会走原生 JSON depiction 渲染。
        if pkg_id and DEPICTIONS_DIR:
            depo_rel = DEPICTIONS_DIR + "/" + pkg_id + "/index.json"
            depo_path = os.path.join(REPO_ROOT, depo_rel)
            if not os.path.isfile(depo_path):
                # 还没本地介绍页：如果是外链，试着抓下来去掉引流按钮，存成本地副本
                ext_url = ""
                for k in fields:
                    if k.lower() in ("depiction", "sileodepiction"):
                        ext_url = fields[k].strip()
                        break
                if ext_url and "g-using.github.io" not in ext_url:
                    st = localize_depiction(pkg_id, ext_url)
                    if st == "dead" or not ext_url.lower().startswith(("http://", "https://")):
                        # 上游那页已经 404（或 control 里写的根本不是 URL，是「Axs」这种垃圾值）：
                        # 留着只会让 Sileo 打开一个加载失败的空白页，干脆去掉字段，
                        # 让客户端回落到 control 里的 Description。
                        for k in [k for k in fields if k.lower() in ("depiction", "sileodepiction")]:
                            fields.pop(k)
                            if k in order:
                                order.remove(k)
                        print("      [介绍页] 去掉无效字段:", pkg_id, "->", ext_url[:40])
            # 还是没有介绍页：按 descriptions.json + control 现场生成一套，
            # 保证每个包都有和「Dock多页」一样的详细介绍页。
            if AUTO_DEPICTION and pkg_id:
                ensure_depiction(depo_path, pkg_id, fields)
            if os.path.isfile(depo_path):
                # 去重：老页面里那行「访问我的源主页」和「软件源」块里的按钮重复
                strip_dup_source_link(depo_path)
                # 补齐「插件信息 / 软件源」两块：加了自定义 depiction 之后 Sileo 就不再
                # 自动画那张详情表了，这里手动补上，保证每个插件页都够详细。
                ensure_detail_block(depo_path, fields)
                # 套用自定义作者 / 自定义简介（手工 / 本地化介绍页不会自动重建）
                apply_depiction_override(depo_path, pkg_id, fields, ov)
                for k in [k for k in fields if k.lower() in ("depiction", "sileodepiction")]:
                    fields.pop(k)
                    if k in order:
                        order.remove(k)
                fields["SileoDepiction"] = REPO_BASE_URL + depo_rel
                if "SileoDepiction" not in order:
                    order.append("SileoDepiction")
                print("      [介绍页]", pkg_id, "->", fields["SileoDepiction"])
        # 包页顶部大图：headers/<Package>.jpg -> header: 字段
        if pkg_id and HEADERS_DIR:
            for ext in ("jpg", "png"):
                hdr_rel = HEADERS_DIR + "/" + pkg_id + "." + ext
                if os.path.isfile(os.path.join(REPO_ROOT, hdr_rel)):
                    for k in [k for k in fields if k.lower() == "header"]:
                        fields.pop(k)
                        if k in order:
                            order.remove(k)
                    fields["header"] = REPO_BASE_URL + hdr_rel
                    if "header" not in order:
                        order.append("header")
                    print("      [头图]", pkg_id, "->", fields["header"])
                    break
        stanzas.append((fields, order))
        print("  [OK]", fn, "->", fields.get("Name", fields.get("Package")), fields.get("Version"))

    # 保护：所有 deb 都解析失败时不要写空索引（会把整个源清空），直接失败以保留旧索引
    if debs and not stanzas:
        print("!! 所有 deb 都解析失败，保留旧索引，不写入")
        raise SystemExit(1)

    # 清理孤儿介绍页：deb 已经从 debs/ 删掉了，depictions/<包名>/ 还留着就一并删掉，
    # 免得源里挂着一堆没人引用的页面。
    if DEPICTIONS_DIR:
        live_pkgs = {(f.get("Package") or "").strip() for f, _ in stanzas}
        depo_root = os.path.join(REPO_ROOT, DEPICTIONS_DIR)
        if os.path.isdir(depo_root):
            for name in sorted(os.listdir(depo_root)):
                path = os.path.join(depo_root, name)
                if os.path.isdir(path) and name not in live_pkgs:
                    shutil.rmtree(path, ignore_errors=True)
                    print("  [清理] 删除孤儿介绍页:", name)
        if AUTO_DEPICTION and save_auto_registry(live_pkgs):
            print("  [介绍页] 更新自动生成清单", AUTO_REGISTRY)

    out_blocks = []
    for fields, order in stanzas:
        lines = []
        for k in order:
            v = fields[k]
            parts = v.split("\n")
            lines.append(f"{k}: {parts[0]}")
            for extra in parts[1:]:
                lines.append(" " + extra)
        out_blocks.append("\n".join(lines))
    # 注意：APT/Cydia/Sileo 的 Packages 格式要求
    # 每个包之间用「空行」分隔。若只用一个换行，
    # 多个包会被解析成同一条记录，Sileo 里只会显示出一个包。
    packages = "\n\n".join(out_blocks)
    if packages and not packages.endswith("\n"):
        packages += "\n"

    # banner 配置 -> sileo-featured.json（Sileo 用它渲染源页顶部横幅 + 「精选」tab）
    if MGR is not None:
        banners_json = []
        for b in MGR_BANNERS:
            f = (b.get("file") or "").strip().lstrip("/")
            if not f:
                continue
            # Sileo 必须看到 title / package 两个键才会渲染 banner；
            # 置为空字符串 = 不显示标题文字、点击不跳转任何包页，只留图片。
            item = {
                "url": REPO_BASE_URL + f,
                "title": "",
                "package": "",
                "hideShadow": bool(b.get("hideShadow", False)),
            }
            banners_json.append(item)
        featured = {
            "class": "FeaturedBannersView",
            "itemSize": "{263, 148}",
            "itemCornerRadius": 12,
            "banners": banners_json,
        }
        feat_path = os.path.join(REPO_ROOT, "sileo-featured.json")
        new_feat = (json.dumps(featured, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        old_feat = open(feat_path, "rb").read() if os.path.exists(feat_path) else b""
        if new_feat != old_feat:
            with open(feat_path, "wb") as f:
                f.write(new_feat)
            print(f"[banner] sileo-featured.json 已更新（{len(banners_json)} 张）")

    # 头部字段（不含 Date，Date 每次都会变，不能拿它判断）
    header_lines = [
        f"Origin: {REPO_ORIGIN}",
        f"Label: {REPO_NAME}",
        f"Suite: {REPO_SUITE}",
        f"Version: 1.0",
        f"Codename: {REPO_CODENAME}",
        f"Architectures: {REPO_ARCHS}",
        f"Components: {REPO_COMPONENTS}",
    ]
    if REPO_ICON:
        header_lines.append(f"Icon: {REPO_ICON}")
    header_lines.append(f"Description: {REPO_DESCRIPTION}")
    header_key = "\n".join(header_lines)

    # 只有包列表或头部字段（源名/描述/头像）真的变化时才重写索引，
    # 否则连带新 Date 的 Release 也不动，
    # 避免 GitHub Actions 因时间戳变化陷入「提交->触发->再提交」死循环。
    # 源主页上的「收录插件 / 分类」数字，每次重建都对齐当前索引
    refresh_home_stats(stanzas)

    pkg_path = os.path.join(REPO_ROOT, "Packages")
    rel_path = os.path.join(REPO_ROOT, "Release")
    changed = True
    if os.path.exists(pkg_path):
        old = open(pkg_path, "rb").read().decode("utf-8", "replace")
        changed = (old != packages) or bool(renamed)
    if not changed and os.path.exists(rel_path):
        old_rel = open(rel_path, "rb").read().decode("utf-8", "replace")
        old_head = []
        for line in old_rel.split("\n"):
            if line.startswith(("Date:", "MD5Sum:", "SHA1:", "SHA256:")):
                break
            old_head.append(line)
        changed = ("\n".join(old_head) != header_key)
    if not changed:
        print("索引无变化，跳过重写。")
        print(f"\n完成：共 {len(stanzas)} 个包（索引未改动）。")
        return

    # 以字节写入 (强制 LF, 避免 Windows 把 \\n 变 \\r\\n 导致 Release 校验和不一致)
    with open(pkg_path, "wb") as f:
        f.write(packages.encode("utf-8"))
    # mtime=0 → 可复现构建：同样的内容永远产出同样的字节，避免 gzip 头里的
    # 时间戳导致每次生成的 Packages.gz 哈希都不同
    with open(os.path.join(REPO_ROOT, "Packages.gz"), "wb") as f:
        with gzip.GzipFile(fileobj=f, mode="wb", mtime=0) as gz:
            gz.write(packages.encode("utf-8"))
    with bz2.open(os.path.join(REPO_ROOT, "Packages.bz2"), "wb") as f:
        f.write(packages.encode("utf-8"))

    def sums(path):
        b = open(path, "rb").read()
        return (hashlib.md5(b).hexdigest(),
                hashlib.sha1(b).hexdigest(),
                hashlib.sha256(b).hexdigest(),
                len(b))

    md5b, sha1b, sha256b = [], [], []
    for fn in ("Packages", "Packages.gz", "Packages.bz2"):
        p = os.path.join(REPO_ROOT, fn)
        if not os.path.exists(p):
            continue
        m, s1, s2, sz = sums(p)
        md5b.append(f" {m} {sz} {fn}")
        sha1b.append(f" {s1} {sz} {fn}")
        sha256b.append(f" {s2} {sz} {fn}")

    date = email.utils.formatdate(time.time(), usegmt=True)
    nl = "\n"
    release = (
        nl.join(header_lines) + "\n"
        f"Date: {date}\n"
        f"MD5Sum:\n{nl.join(md5b)}\n"
        f"SHA1:\n{nl.join(sha1b)}\n"
        f"SHA256:\n{nl.join(sha256b)}\n"
    )
    with open(os.path.join(REPO_ROOT, "Release"), "wb") as f:
        f.write(release.encode("utf-8"))

    print(f"\n完成：共 {len(stanzas)} 个包。已生成/更新 Packages / Packages.gz / Packages.bz2 / Release。")



# ---------------- 包页「插件信息 / 软件源」详情块 ----------------
# Sileo 对「没有自定义 depiction」的包会自动渲染一张详情表（包 ID / 版本 / 架构 /
# 作者 / 依赖 / 分类 / 大小，再加 源名称 / 源地址 / 访问源主页）。一旦包上有自定义
# depiction，这张表就不出现了，页面反而变简陋。所以这里把同样的信息补进本地介绍页：
# 顶部「插件信息」表 + 末尾「软件源」块，和 Sileo 原生页一个样。

def _human_size(n):
    try:
        v = float(n)
    except (TypeError, ValueError):
        return ""
    for unit in ("B", "KB", "MB", "GB"):
        if v < 1024 or unit == "GB":
            return ("%d %s" % (v, unit)) if unit == "B" else ("%.1f %s" % (v, unit))
        v /= 1024.0
    return ""


def _oneline(value):
    return " ".join(str(value or "").split())


def _detail_blocks(fields):
    def row(title, text):
        text = _oneline(text)
        if not text:
            return None
        return {"class": "DepictionTableTextView", "title": title, "text": text}

    author = _oneline(fields.get("Author") or fields.get("Maintainer"))
    maint = _oneline(fields.get("Maintainer"))
    rows = [
        row("包 ID", fields.get("Package")),
        row("版本", fields.get("Version")),
        row("适用架构", fields.get("Architecture")),
        row("作者", author),
    ]
    if maint and maint != author:
        rows.append(row("维护者", maint))
    rows += [
        row("完整依赖", fields.get("Depends")),
        row("分类", fields.get("Section")),
        row("包大小", _human_size(fields.get("Size"))),
    ]
    info = [{"class": "DepictionHeaderView", "title": "插件信息",
             "useBoldText": True, "useBottomMargin": False}]
    info += [r for r in rows if r]
    info.append({"class": "DepictionSpacerView", "spacing": 10})

    source = [
        {"class": "DepictionSeparatorView"},
        {"class": "DepictionSpacerView", "spacing": 12},
        {"class": "DepictionHeaderView", "title": "软件源",
         "useBoldText": True, "useBottomMargin": False},
        row("源名称", REPO_NAME),
        row("源地址", REPO_BASE_URL),
        {"class": "DepictionButtonView", "text": "访问软件源主页",
         "action": REPO_BASE_URL},
        {"class": "DepictionSpacerView", "spacing": 8},
    ]
    return info, source


def strip_dup_source_link(path):
    """修掉介绍页里重复的源主页入口（幂等）。

    老版本生成器在「软件源」块之外又加了一行 DepictionTableButtonView
    「访问我的源主页」，加上块里的「访问软件源主页」按钮，Sileo 页面上就是
    两个一模一样的入口。这里把那一行连同它前面的占位删掉；顺手把按钮上的
    openExternal 去掉，让它走内嵌浏览器而不是跳出 Sileo。
    """
    try:
        with open(path, "r", encoding="utf-8") as f:
            doc = json.load(f)
    except Exception:
        return False
    views = None
    tabs = doc.get("tabs")
    if isinstance(tabs, list) and tabs and isinstance(tabs[0], dict):
        if isinstance(tabs[0].get("views"), list):
            views = tabs[0]["views"]
    elif isinstance(doc.get("views"), list):
        views = doc["views"]
    if views is None:
        return False
    changed = False
    kept = []
    for v in views:
        if not isinstance(v, dict):
            kept.append(v)
            continue
        if v.get("class") == "DepictionTableButtonView" and "源主页" in str(v.get("title") or ""):
            # 连带清掉紧贴在前面的纯占位（老模板：spacer 8 -> 按钮 -> 分隔线）
            if kept and isinstance(kept[-1], dict) \
                    and kept[-1].get("class") == "DepictionSpacerView":
                kept.pop()
            changed = True
            continue
        if "openExternal" in v:
            v.pop("openExternal", None)
            changed = True
        kept.append(v)
    if not changed:
        return False
    views[:] = kept
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False, indent=2)
            f.write("\n")
    except Exception as e:
        print("      [详情] 写入失败:", path, e)
        return False
    print("      [详情] 去掉重复的源主页入口:", os.path.basename(os.path.dirname(path)))
    return True


def _depiction_views(doc):
    tabs = doc.get("tabs")
    if isinstance(tabs, list) and tabs and isinstance(tabs[0], dict) and isinstance(tabs[0].get("views"), list):
        return tabs[0]["views"]
    if isinstance(doc.get("views"), list):
        return doc["views"]
    return None


def apply_depiction_override(path, pkg_id, fields, ov):
    """把自定义作者 / 版本 / 简介同步到已有介绍页（幂等）。

    自动生成的介绍页在 ensure_depiction 里已经按覆盖后的字段重建；这里主要照顾
    手工写的 / 从上游本地化来的介绍页：
      - 插件信息表里的「作者」改成自定义作者，「维护者」行去掉（已统一写入 Author）；
      - 插件信息表里的「版本」改成自定义版本号；
      - 第一段独立 Markdown 简介（详情介绍）替换成自定义文案。
    """
    if not isinstance(ov, dict) or not ov:
        return False
    author = (ov.get("author") or "").strip()
    version = (ov.get("version") or "").strip()
    desc = (ov.get("description") or "").strip()
    if not author and not desc and not version:
        return False
    try:
        with open(path, "r", encoding="utf-8") as f:
            doc = json.load(f)
    except Exception as e:
        print("      [自定义] 读取介绍页失败，跳过:", path, e)
        return False
    views = _depiction_views(doc)
    if views is None:
        return False
    changed = False
    if author or version:
        kept = []
        for v in views:
            if isinstance(v, dict) and v.get("class") == "DepictionTableTextView":
                title = str(v.get("title") or "")
                if title == "作者" and author:
                    if v.get("text") != author:
                        v["text"] = author
                        changed = True
                    kept.append(v)
                    continue
                if title == "维护者" and author:
                    changed = True
                    continue
                if title == "版本" and version:
                    if v.get("text") != version:
                        v["text"] = version
                        changed = True
                    kept.append(v)
                    continue
            kept.append(v)
        views[:] = kept
    if desc and pkg_id not in _load_auto_registry():
        for v in views:
            if isinstance(v, dict) and v.get("class") == "DepictionMarkdownView":
                md = str(v.get("markdown") or "")
                if md.strip():
                    if md.strip() != desc:
                        v["markdown"] = desc
                        changed = True
                    break
    if not changed:
        return False
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False, indent=2)
            f.write("\n")
    except Exception as e:
        print("      [自定义] 写入介绍页失败:", path, e)
        return False
    print("      [自定义] 已更新介绍页:", pkg_id)
    return True


def ensure_detail_block(path, fields):
    """给本地介绍页补 插件信息 / 软件源 两块；已有就跳过（幂等）。"""
    try:
        with open(path, "r", encoding="utf-8") as f:
            doc = json.load(f)
    except Exception as e:
        print("      [详情] 读取失败，跳过:", path, e)
        return False
    if "插件信息" in json.dumps(doc, ensure_ascii=False):
        return False
    info, source = _detail_blocks(fields)
    if len(info) <= 1:
        return False
    views = None
    tabs = doc.get("tabs")
    if isinstance(tabs, list) and tabs and isinstance(tabs[0], dict):
        if not isinstance(tabs[0].get("views"), list):
            tabs[0]["views"] = []
        views = tabs[0]["views"]
    elif isinstance(doc.get("views"), list):
        views = doc["views"]
    else:
        return False
    views[:0] = info + [{"class": "DepictionSeparatorView"}]
    views.extend(source)
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False, indent=2)
            f.write("\n")
    except Exception as e:
        print("      [详情] 写入失败:", path, e)
        return False
    print("      [详情] 已补插件信息:", os.path.basename(os.path.dirname(path)))
    return True

if __name__ == "__main__":
    if "--check" in sys.argv:
        raise SystemExit(0 if check_release() else 1)
    main()


