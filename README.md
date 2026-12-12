# llvm-objdump 批量调用与多进程并行实验

针对一组真实的 LLVM 构建目标文件，生成按路径排序的完整反汇编文本。比较两种优化：一次调用处理多个文件，减少进程启动次数；同时运行多个 `llvm-objdump` 子进程，缩短等待时间。实验只改变工具的调用和调度方式，不修改 LLVM 解码器。

## 如何运行

使用 Python 3.11+、Bash 和本地 LLVM Ninja 构建。正式实验平台为 Apple Silicon macOS，脚本使用 Unix `resource` 模块。计时、输出校验、汇总与 SVG 绘图只使用 Python 标准库，不需要 AI 服务。以下命令均从本项目根目录执行。

### 1. 准备构建

若已有构建，直接将 `BUILD` 设为它的绝对路径，跳到下一步。需包含 `bin/llvm-objdump`，以及 `lib/Support/CMakeFiles/LLVMSupport.dir` 和 `lib/Target/AArch64/CMakeFiles/LLVMAArch64CodeGen.dir` 内的 `.o` 文件。脚本不会修改该构建。

从头构建时，准备 Clang、CMake、Ninja、Git 和足够的磁盘空间。在 Apple Silicon 上使用以下配置，`SRC` 与 `BUILD` 请指定为新的目录：

```bash
SRC="$PWD/../llvm-src"
BUILD="$PWD/../llvm-build"
git clone --filter=blob:none --no-checkout https://github.com/llvm/llvm-project.git "$SRC"
git -C "$SRC" checkout --detach 57721b7c631b3dacc8f59b2467992e3ff4866cc6
cmake -S "$SRC/llvm" -B "$BUILD" -G Ninja \
  -DCMAKE_BUILD_TYPE=Debug -DLLVM_ENABLE_ASSERTIONS=ON \
  -DLLVM_ENABLE_PROJECTS=clang -DLLVM_TARGETS_TO_BUILD=host
cmake --build "$BUILD" -j 4 --target llvm-objdump LLVMSupport LLVMAArch64CodeGen
```

非 AArch64 主机需同时启用本机和 AArch64 后端，如 x86-64 上使用 `-DLLVM_TARGETS_TO_BUILD='X86;AArch64'`。工具版本、编译器、SDK、构建路径和硬件均可能影响输出摘要及耗时。重建后应比较同一构建各配置间的结果，而非要求跨机器哈希值相等。

### 2. 测试及计时

```bash
python3 -B -m unittest -v test_benchmark
# 快速检查：两组负载各选前 9 个文件，默认 1 个区组、5 种配置
bash reproduce.sh "$BUILD" quick-new --mode quick
# 主实验：全部目标文件，7 个区组，含 2 和 8 个并行进程的扩展测试
bash reproduce.sh "$BUILD" results-full --mode full --scaling
# 独立复跑：更改执行顺序，3 个区组
bash reproduce.sh "$BUILD" results-check --mode full --scaling --blocks 3 --seed 20261214
```

每个输出目录必须尚不存在。若已解压含归档数据的课程包，重测时请将后两个输出目录替换为 `full-new` 和 `check-new`，不要覆盖原记录。可用 `PYTHON=python3.12 bash reproduce.sh ...` 选择解释器。建议接电、减少其他负载，并为实验临时输出至少留出 1 GiB（编译空间另计）。

## 对照与计量

| 配置 | 每次文件数 | 进程上限 | 输出 |
|---|---:|---:|---|
| `direct` | 1 | 1 | 直接串行写入同一文件 |
| `baseline` | 1 | 1 | 分片后有序合并 |
| `batch` | 8 | 1 | 分片后有序合并 |
| `parallel` | 1 | 4 | 分片后有序合并 |
| `combined` | 8 | 4 | 分片后有序合并 |
| `batch-j2` / `batch-j8` | 8 | 2 / 8 | 分片后有序合并 |

- `benchmark.py` 为每个负载用直接串行方式预热并生成参照。随后在每个区组中随机排列配置。端到端计时含子进程运行、写出和必要的合并，不含输入清点和输出校验。首个区组逐字节比对并核对文件顺序，每轮都核验 SHA-256，最后复查输入清单。
- `summarize.py` 验证完成标志、区组完整性及结果等价性，生成统计、交互对照和耗时图。`speedup_vs_direct` 为直接串行的耗时中位数除以当前配置的耗时中位数；`speedup_vs_spool` 改以分片串行为对照。
- `profile_layout.py` 在计时之外逐文件、逐批次统计输出字节，以检查固定批次的负载是否均衡。`reproduce.sh` 按顺序运行以上三个步骤；遇到失败则停止，详情见对应运行目录的 `logs/` 和 `rounds.csv`。

## 复算与绘图

公开仓库只包含源码。下列命令以已生成或随课程包提供的 `results-full/`、`results-check/` 为输入，无需重新编译 LLVM。只做复算时不需要 `BUILD`。汇总命令会更新派生文件，不会覆盖原始轮次记录。

```bash
python3 -B summarize.py results-full
python3 -B summarize.py results-check
python3 -B figures.py
```

`figures.py` 读取脚本旁的 `results-full/`（两组负载、`--scaling`、含 `layout-chunks.csv`），重绘 `fig1.svg` 和 `fig2.svg`。图 1 的范围按原实验设置为 0–25 秒，其他机器如超出范围，请优先查看自动缩放的 `wall-time.svg`。在 macOS 上可安装 Pillow 并使用 `--png` 附加导出 PNG，要求系统有 Hiragino Sans GB 字体。

| 文件 | 内容 |
|---|---|
| `environment.json`、`inputs.json` | 环境、版本、参数、随机种子及输入清单和摘要 |
| `rounds.csv`、`complete` | 预热和正式轮次原始记录、计时阶段完成标志 |
| `summary.csv`、`interactions.csv`、`wall-time.svg` | 统计结果、交互对照及耗时图 |
| `layout-files.csv`、`layout-chunks.csv` | 逐文件与逐批次输出量；同一批输入在课程包只归档主实验的一份 |

完整反汇编文本只在运行时保留。分享新运行结果前请检查 `environment.json` 中的本地路径及设备信息。
