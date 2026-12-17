# QQ 群聊图片清理工具（Reload）

> 一款带 Fluent 界面的 **腾讯 QQ 桌面端** 群聊图片清理工具：找出被动缓存的海量群图片，按年月筛选后批量删除，把被“偷走”的几十 GB 硬盘空间拿回来。

<p align="center">
  <img src="assets/qq_cleaner使用示意.gif" alt="使用示意" width="760">
</p>

---

## ⚠️ 先读这一段：扫描路径必须选到 **Image** 文件夹

这个工具会删除文件，所以路径必须选对。**反复强调：路径一定要精确到 QQ 的 `Image` 文件夹，也就是 `...\Tencent Files\<你的QQ号>\Image` 这一层。**

```
✅ 正确： C:\Users\<你>\Documents\Tencent Files\123456789\Image
✅ 正确： E:\QQfiles\123456789\Image          （改过存储位置的用户）
❌ 错误： C:\Users\<你>\Documents
❌ 错误： C:\Users\<你>\Documents\Tencent Files
❌ 错误： C:\Users\<你>\Documents\Tencent Files\123456789
❌ 错误： ...\Image\Group2                     （Group2 是 Image 的子目录）
❌ 错误： D:\、E:\ 这类整个磁盘根目录
```

**为什么必须选到 `Image`？** 因为程序把“所选目录及其子目录里的所有图片”当作清理范围。如果选到 `Documents`，微信、QQ 的聊天记录图片、你自己放在文档里的截图都会被算进来；选到 `Tencent Files`，会把其他 QQ 号的缓存混在一起。**只有选到 `Image`，清理范围才恰好是 QQ 的群聊图片缓存，不会碰到其他系统图片和个人文件。**

> 程序还有一道保险：删除时只允许删除当前扫描根目录**以内**的图片文件，根目录之外的一条都不会删。但这道保险不能替代你选对路径——选错根目录，等于把“允许删除的范围”放大到了不该放大的地方。
>
> **再说一遍：路径选到 `...\<QQ号>\Image`，不要选它的上级，也不要选 `Group2`。**

---

## 🙏 致谢与原项目

本项目基于 [konsheng（王延文）](https://github.com/konsheng) 的
[QQ-Group-Images-Cleaner](https://github.com/konsheng/QQ-Group-Images-Cleaner-Reload) 重构而来。
原始的扫描思路、双层映射分析、界面骨架都来自原作者，感谢他做了最艰苦的探索。

本仓库（Reload）在此基础上补齐了缓存与增量扫描、内容筛选（NSFW / 截图 / 超长图 / GIF）、白名单、多选与框选、深色主题与双语，并整理成可直接打包发布的工程结构。
原项目的版权与署名保留在 [LICENSE](LICENSE) 中。

---

## 📚 背景：为什么 QQ 会悄悄吃掉几十 GB

QQ 桌面端会把你在**任何**群聊里“看到”的图片——包括你从没点开过的群、被屏蔽的群——全部下载并缓存在本地，路径大致是：

```
Documents\Tencent Files\<QQ号>\Image\Group2\<两位>\<两位>\...
```

更麻烦的是，`Group2` 采用**双层映射**：先按哈希分成两级短目录，图片文件名也被打散。想手动按日期清理，几乎不可能。

<p align="center">
  <img src="assets/QQ Group2群聊文件夹双层映射存储图片.png" alt="Group2 双层映射" width="720">
</p>

<p align="center">
  <img src="assets/双层映射第一重.png" alt="第一重映射" width="560">
</p>

QQ 自带的清理工具又慢又不彻底：

<p align="center">
  <img src="assets/QQ自带的扫描工具.png" alt="QQ 自带扫描工具" width="720">
</p>

本工具就是为解决这件事：**一分钟内扫完，按年月看清楚，选中的才删。**

---

## ✨ 主要功能

- **快速扫描**：30 万张图片量级的 `Image` 目录通常一分钟内扫完；扫描中可随时取消。
- **按年月清理**：表格按年月聚合文件数与占用空间，支持“开始年月～结束年月”闭区间删除，也支持勾选多个离散月份。
- **缩略图预览**：右侧预览当前月份图片；单击选中、`Ctrl` 单选、`Shift` 连选、空白处拖拽框选；右键可打开 / 打开所在目录 / 加白名单 / 删除。每页档位 20 / 50 / 100 / 500 / 1000，左右两栏各自记忆；缩略图异步解码 + 两级缓存，大页码也不冻窗。
- **删除前确认**：弹窗展示删除范围、月份数、文件数、总大小与随机缩略图，避免手滑。
- **两种删除方式**：永久删除，或移入回收站。删除后只增量重排，不重建整页。
- **内容筛选（全部本地运行）**：
  - NSFW 检测（ONNX 双模型，图片不出本机）；
  - 截图 / 文字密集识别；
  - 超长图、GIF 分类；
  - 白名单：选中图片点「加入白名单」不再标红，点「移出白名单」随时恢复。
- **缓存与增量扫描**：扫描结果缓存到用户数据目录，二次启动秒开；目录没变就跳过重扫。
- **界面**：浅色 / 深色 / 跟随系统，中文 / English，记住上次选择。

<p align="center">
  <img src="assets/扫描结果.png" alt="扫描结果" width="760">
</p>

---

## 📦 下载与安装

### 方式一：直接下载 exe（推荐）

到 [Releases](https://github.com/lsp013/QQ-Group-Images-Cleaner-Reload/releases) 页面下载
`QQ-Group-Images-Cleaner.exe`，双击运行。无需安装 Python。

> 首次启动 Windows 可能提示“未知发布者”（未签名），选择「更多信息 → 仍要运行」即可。

### 方式二：从源码运行

```bash
git clone https://github.com/lsp013/QQ-Group-Images-Cleaner-Reload.git
cd QQ-Group-Images-Cleaner-Reload
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python qq_group_images_cleaner.py
```

需要 Python 3.10+（Windows 10/11）。

---

## 🚀 使用步骤

1. **选路径（最关键的一步）**：输入 QQ 号自动定位，或点“选择文件夹”。
   **务必选到 `...\Tencent Files\<QQ号>\Image` 这一层**，见文首的路径对照表。
2. 点「扫描」。扫描中按钮会变成「取消」。
3. 在表格里查看各年月的文件数和占用空间，勾选要清理的月份（或不勾选，直接用起止年月）。
4. 点「删除」，在确认窗口中核对范围、数量、大小和缩略图。
5. 确认后删除。建议第一次先用「移入回收站」模式，确认没问题再改成永久删除。

<p align="center">
  <img src="assets/自动定位存储文件夹.png" alt="自动定位" width="720">
</p>

<p align="center">
  <img src="assets/删除前确认.png" alt="删除前确认" width="720">
</p>

---

## 🛡️ 安全与隐私

- **只删图片**：只处理 `.jpg/.jpeg/.png/.gif/.bmp/.webp`，其他文件一律跳过。
- **只在根目录内删**：删除前校验目标路径必须位于当前扫描根目录之下，否则拒绝。
- **本地推理**：NSFW / 截图 / 分类全部在本机完成，不上传任何图片。
- **缓存位置**：`%LOCALAPPDATA%\QQ-Group-Images-Cleaner\`（扫描缓存、NSFW 分数、截图分数、分类、白名单都在这里），删除缓存不影响 QQ 本身。
- **不可逆提醒**：永久删除模式无法恢复。重要数据请先备份，或先用回收站模式。

---

## ❓ 常见问题

**Q：扫描结果是 0，或者只扫到很少的图片？**
A：先确认路径选到了 `Image` 层（不是 `Group2`），再确认这个 QQ 号确实在本机缓存过群图片。改过 QQ 存储位置的用户，请选新位置的 `...\<QQ号>\Image`。

**Q：我会不会把系统图片、微信图片、个人照片一起删掉？**
A：**只要路径选到 `Image`，就不会。** 这是本文档第三次强调：路径必须是 `...\Tencent Files\<QQ号>\Image`。选到 `Documents` 或磁盘根目录，清理范围就会扩大到那些目录下的所有图片——程序仍然只删你确认过的月份，但范围本身已经错了。**选错路径时请立刻取消，不要点删除。**

**Q：删完图片，QQ 群里的图片还能看吗？**
A：删除的是本地缓存，不是聊天记录本身。再次点开时 QQ 会重新从服务器下载（前提是服务器上还在）。

**Q：为什么第二次启动这么快？**
A：扫描结果缓存到了用户数据目录；目录没变化时直接回放，目录有变化时只增量重扫变化的子目录。

**Q：NSFW 模型文件在哪？找不到模型怎么办？**
A：源码运行时在仓库的 `models/` 目录（`320n.onnx`、`anime_nsfw_nano.onnx`）；exe 版本已内置。缺失时该功能会提示而不会崩溃。

---

## 🧪 开发与测试

```bash
# 默认回归套件（34 套，离屏运行）
python tests/run_all_checks.py

# 额外运行需要真实 QQ 目录 / 真实窗口的套件（共 38 套）
python tests/run_all_checks.py --all
```

目录结构：

```
qq_group_images_cleaner.py   程序入口
lib/                         界面、扫描、缓存、筛选、删除等模块
models/                      NSFW ONNX 模型
assets/                     图标与文档截图
tests/                       回归套件与 test_core.py
tools/                       缓存重建 / 迁移 / 清理等维护脚本
QQ-Group-Images-Cleaner.spec PyInstaller 打包配置
version.txt                  Windows 版本资源（0.0.3）
```

打包 exe：

```bash
pip install -r requirements-build.txt
pyinstaller --clean --noconfirm QQ-Group-Images-Cleaner.spec
# 产物：dist/QQ-Group-Images-Cleaner.exe
```

---

## 📄 许可证

[MIT](LICENSE) © 2026 konsheng（王延文）与 QQ Group Images Cleaner contributors。
