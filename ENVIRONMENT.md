# InkElf 开发环境信息

> 快照时间：2026-11-26 21:55（Asia/Shanghai）
> 用途：把本文档提供给别人或别的对话时，可完整复现本项目的开发环境。

## 1. 系统

| 项 | 值 |
|---|---|
| 系统 | Windows 11（注册表 ProductName 显示 "Windows 10 Home China"，DisplayVersion 25H2），版本 `Microsoft Windows NT 10.0.26200.0`，Build 26200.9974，64 位 |
| 用户 / 工作目录 | `LINK`，工作目录 `E:\Projects\InkElf` |
| CPU | Intel64 Family 6 Model 189 Stepping 1，8 逻辑处理器 |
| 时区 / 区域 | Asia/Shanghai；控制台代码页 `cp936`（GBK） |
| Shell | Windows PowerShell 5.1.26100.9818（读取 UTF-8 无 BOM 文件时需显式 `-Encoding UTF8`，否则中文显示为乱码） |

## 2. 项目

- 根目录：`E:\Projects\InkElf`
- Git：分支 `main`，HEAD `0d4e179 Add InkElf game implementation, procedural art and docs`；remote `https://github.com/LinkDevCodes/InkElf.git`
- 结构：

```
E:\Projects\InkElf\
├─ src\main.py                 # 入口，支持 --mute / --seed N / --dump-assets
├─ src\inkelf\{__init__,config,utils,fonts,art,sound,entities,game}.py
├─ assets\                     # 程序化生成的贴图/音效（3 个文件）
├─ exports\                    # 结算生态图导出目录（.gitkeep）
├─ README.md                   # UTF-8 无 BOM
├─ proposal.md                 # 游戏方案书
├─ LICENSE                     # Apache-2.0
├─ LICENSE-PYGAME.txt          # pygame LGPL 2.1
└─ .gitignore                  # 忽略 .venv/、exports/、__pycache__/ 等
```

- 文档与源码均为 UTF-8（无 BOM）；PowerShell 下按 GBK 读取会显示乱码，并非文件损坏。

## 3. 机器上的 Python

| 解释器 | 路径 | 说明 |
|---|---|---|
| CPython 3.15.1 | `C:\Python315\python.exe` | `py` 启动器与 PATH 的默认版本 |
| CPython 3.13.14 | `D:\Program Files\Python\Python313\python.exe` | 项目 venv 的基座，MSC v.1944 64 位，自带 pip 26.1.2 |
| CPython 2.7 | `D:\Program Files\Python\Python27\python.exe` | 遗留版本 |
| MSYS2 MinGW 3.14.5 | `D:\Program Files\msys2\ucrt64\bin\python.exe` | wheel 标签为 `mingw_x86_64_ucrt_gnu`，无法安装 PyPI 的 `win_amd64` 二进制轮子，不用于本项目 |

## 4. 项目虚拟环境

- 路径：`E:\Projects\InkElf\.venv`（PyCharm 项目解释器）
- 解释器：`E:\Projects\InkElf\.venv\Scripts\python.exe`
  - CPython **3.13.14**，64 位（MSC v.1944）
  - `sysconfig.get_platform()` = `win-amd64`
  - 扩展后缀 `.cp313-win_amd64.pyd`
- pip：**26.3**
- site-packages：`E:\Projects\InkElf\.venv\Lib\site-packages`
- 已安装包（`pip freeze`，`pip check` 无冲突）：

```
pygame==2.6.1          # 内置 SDL 2.28.4，渲染与字体烟测通过
py2exe==0.14.2.0       # 要求 Python >=3.10,<3.15，依赖已装齐
pefile==2024.8.26
packaging==26.4
cachetools==8.0.3
```

- 从零重建：

```bat
"D:\Program Files\Python\Python313\python.exe" -m venv E:\Projects\InkElf\.venv
E:\Projects\InkElf\.venv\Scripts\python.exe -m pip install pygame py2exe
```

- 烟测输出：

```
pygame 2.6.1 (SDL 2.28.4, Python 3.13.14)
py2exe 0.14.2.0 -> E:\Projects\InkElf\.venv\Lib\site-packages\py2exe\__init__.py
```

- 说明：更早的 `.venv` 由 MSYS2 MinGW Python 3.14.5 创建，pip 无法匹配任何 `win_amd64` 轮子，且 pygame 官方没有 3.14 的轮子（最高支持 3.13），因此改用官方 CPython 3.13.14 重建。

## 5. PyCharm 配置

- 版本：PyCharm 2026.1.2，安装目录 `D:\Program Files\JetBrains\PyCharm 2026.1.2`
- SDK 表（`%APPDATA%\JetBrains\PyCharm2026.1\options\jdk.table.xml`）中项目 SDK 名为 `Python 3.15 (.venv) (3)`（名字是历史遗留，仅显示用），实际 `homePath` 为 `E:/Projects/InkElf/.venv/Scripts/python.exe`，版本识别为 **Python 3.13.14**
- `.idea\misc.xml`、`.idea\InkElf.iml` 均指向该 SDK；`.venv` 已在模块设置中 exclude
- SDK 表中另有一条指向 `E:/Projects/InkElf/.venv/bin/python.exe` 的旧条目（文件已不存在，属历史残留，可忽略或在 PyCharm 中删除）
- 建议运行配置：Script path = `E:\Projects\InkElf\src\main.py`，Working directory = `E:\Projects\InkElf`

## 6. 运行与打包

```bat
:: 运行（在项目根目录）
E:\Projects\InkElf\.venv\Scripts\python.exe src\main.py
E:\Projects\InkElf\.venv\Scripts\python.exe src\main.py --mute --seed 42
E:\Projects\InkElf\.venv\Scripts\python.exe src\main.py --dump-assets
```

py2exe 0.14 使用新 API，建议新建 `build.py`：

```python
from py2exe import freeze

freeze(
    windows=[{"script": "src/main.py", "dest_base": "InkElf"}],
    options={"dist_dir": "dist", "bundle_files": 3, "compressed": 1},
)
```

执行 `E:\Projects\InkElf\.venv\Scripts\python.exe build.py`，产物在 `dist\`。若生成的 exe 提示缺少 SDL2 DLL，用 `data_files` 把 `pygame\` 目录下的 DLL 一并打进包。

## 7. 注意事项

1. 本项目必须使用官方 CPython（win_amd64）创建 venv，不能用 MSYS2 MinGW 版 Python，否则无法安装 pygame/py2exe 的官方轮子。
2. 机器上有多个 Python，命令行里务必使用 `.venv\Scripts\python.exe` 全路径，避免误用 `C:\Python315` 或 MSYS2 的 Python。
3. pip 可直连 PyPI，但下载速度偏慢（实测约 20 kB/s），安装大包需预留时间。
4. 当前仓库没有 `requirements.txt`；如需锁定版本，内容为 `pygame==2.6.1`、`py2exe==0.14.2.0`。
5. 某些受沙箱限制的自动化会话无法直接写入 `E:\Projects\InkElf`（文件权限本身正常），安装依赖或执行构建脚本时可能需要额外授权。
