# guarded_pdf

在 [pikepdf](https://pikepdf.readthedocs.io/) 之上实现"受保护拼页"：来自禁止
内容复制（`extract`）或高清打印（`print_highres`）的文档的页面，拼入新稿后
仍然带着各自的权限位，保存时强制写出对应的加密限制。

不 monkey-patch pikepdf；未启用 `guarded_pages` 时完全沿用 pikepdf 原入口行为。

## 规则摘要

### 建稿与导入

```python
from guarded_pdf import Pdf

dst = Pdf.new(guarded_pages=True)      # 带权限跟踪的空稿
# 等价写法：Pdf(guarded_pages=True)
# Pdf.new() / Pdf() / Pdf(guarded_pages=False) 返回原生 pikepdf.Pdf，行为不变

dst.import_pages(src, indices)         # 返回 None
```

- `src` 为另一个已打开的 `pikepdf.Pdf`（或本库的 `GuardedPdf`）。
- `indices` 必须是**非空元组**，元素为未越界的非负整数；`bool` 无效。
- 页号从 0 起；顺序照元组；重复页各占一项，复制效果等同 `pages.append`。
- 参数不符抛 `ValueError`；导入失败时目标页序与权限表保持不变。
- 普通来源按导入时的 `src.allow.extract / src.allow.print_highres` 取值
  （用所有者口令打开也一样，取的是文档记录的 `allow`）。
- 来源本身是受保护稿时，逐页继承该页自己的权限。
- 页面是深拷贝进目标稿的；来源随后关闭或改动不影响已导入页及其权限。

### 页序与权限

- `del dst.pages[i]` 与 `del dst.pages[a:b]` 按原生规则删页，权限表同步删除。
- 其余 `pages` 改动（`append/extend/insert/remove/pop/clear/reverse/赋值`）
  以及 `dst.add_blank_page()` 一律抛 `ValueError`。
- `dst.page_permissions() -> (extract, print_highres)`：各项在**所有剩余页都
  允许**时为 `True`；空稿返回 `(True, True)`。
- 直接改底层页树（`dst.native.Root.Pages ...`）不在本库范围内。

### 保存

```python
dst.save(out, encryption=pikepdf.Encryption(
    owner="...", user="...", R=6, aes=True,
    allow=pikepdf.Permissions(extract=False, print_highres=False),
))
```

- 任一权限位为 `False` 时：必须传 `R=6、aes=True` 的 `pikepdf.Encryption`，
  且 `allow` 中对应项也必须为 `False`（可以更严）。
- 省略或不符要求抛 `ValueError`，校验在任何输出写入之前完成，输出不动。
- 两项均为 `True` 时按 pikepdf 原规则保存（可不加密）。
- 重开后用 `pikepdf.open(...).allow` 查写入的限制。
- `progress` 回调可在同一线程内删除本稿页面（新权限立即可见），也可调
  `save` 另存到别的目标：另存使用删页后的状态；外层保存仍使用**调用时**
  快照的页序与权限。

#### 回调隔离是怎么做到的

qpdf 的底层写入器在进度早期（stage 0/26 附近）才读取页树，回调里直接删页会
污染外层输出。本库的 `save` 因此分两步：

1. 先把**调用时**的页序与权限完整渲染进一块与活对象解耦的内存缓冲
   （加密校验在此之前完成，不合规直接 `ValueError`，不产生任何输出）；
2. 再把缓冲字节写到目标，并在写入前后驱动用户的 `progress(0)` /
   `progress(100)`。此时外层写入器已结束，回调里删页立即作用于活对象
   （`page_permissions()` 立刻反映新值，嵌套另存看到删后状态），但无法触及
   已经定型的外层字节。路径目标通过临时文件原子替换，回调抛异常时目标文件
   不会出现或保持原样。

完整示例见 [`examples/usage.py`](examples/usage.py)，行为测试见
[`tests/test_guarded.py`](tests/test_guarded.py)（47 个用例）。
