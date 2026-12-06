# SPDX-License-Identifier: MPL-2.0
"""拼页与保存用法示例（guarded_pdf）。

运行:
    python -I examples/usage.py /tmp/guarded_demo
"""

from __future__ import annotations

import io
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pikepdf

from guarded_pdf import Pdf


def build_source(outdir: Path) -> tuple[pikepdf.Pdf, pikepdf.Pdf]:
    """造两个来源：一个普通 PDF，一个禁止复制/高清打印的加密 PDF。"""
    plain = pikepdf.Pdf.new()
    plain.add_blank_page(page_size=(595, 842))
    plain.add_blank_page(page_size=(595, 842))

    locked = pikepdf.Pdf.new()
    locked.add_blank_page(page_size=(420, 595))
    locked_buf = io.BytesIO()
    locked.save(
        locked_buf,
        encryption=pikepdf.Encryption(
            owner="owner-pw",
            user="user-pw",
            R=6,
            aes=True,
            allow=pikepdf.Permissions(extract=False, print_highres=False),
        ),
    )
    locked_buf.seek(0)
    # 用所有者口令打开，allow 里记录的限制仍然保留
    locked = pikepdf.open(locked_buf, password="owner-pw")
    return plain, locked


def main(outdir: Path) -> None:
    outdir.mkdir(parents=True, exist_ok=True)
    plain, locked = build_source(outdir)

    # 1) 建带保护的空稿（Pdf(guarded_pages=True) 等价）
    dst = Pdf.new(guarded_pages=True)
    assert dst.page_permissions() == (True, True)  # 空稿视为全部允许

    # 2) 拼页：顺序照元组，重复页各占一项；返回 None
    dst.import_pages(plain, (1, 0))
    dst.import_pages(locked, (0, 0))
    print("当前权限 (extract, print_highres):", dst.page_permissions())
    # -> (False, False)：受保护页的限制被逐页继承

    # 3) 普通删页规则不变；删完后限制可能解除
    del dst.pages[2:4]  # 删掉两页受保护页
    print("删页后权限:", dst.page_permissions())  # -> (True, True)

    # 重新加回一页受限制的，演示保存规则
    dst.import_pages(locked, (0,))
    print("再次拼入后权限:", dst.page_permissions())  # -> (False, False)

    # 4) 保存：存在 False 项时必须给 R=6 + AES 的 Encryption，
    #    allow 对应项也必须为 False（可以更严）
    out = outdir / "merged.pdf"
    dst.save(
        out,
        encryption=pikepdf.Encryption(
            owner="owner-pw",
            user="user-pw",
            R=6,
            aes=True,
            allow=pikepdf.Permissions(extract=False, print_highres=False),
        ),
    )

    # 5) 重开后用 allow 查写入的限制
    with pikepdf.open(out, password="user-pw") as check:
        print("重开校验:", check.allow.extract, check.allow.print_highres)
        # -> False False

    dst.close()
    plain.close()
    locked.close()
    print("输出文件:", out)


if __name__ == "__main__":
    target = Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/guarded_demo")
    main(target)
