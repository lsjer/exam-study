# 期末刷题教练 · exam-study

把杂乱的历年试卷照片整理成可追溯题库，按题型从必要基础开始教学生做题。面向可能没有听过课、希望学会做题的大学生。

每次由一个 agent 独立执行。核心指令使用普通 Markdown、相对路径和 JSON 状态，可用于能够读取这些文件的 skill 环境，不依赖子 agent 或特定模型服务。

## 核心能力

- **大量照片分批处理：** 建立材料清单，关联跨页题，区分重复照片、重复考题和变式。
- **按题型学：** 同时记录知识点、题目任务和解题方法，制作有适用条件的做题卡。
- **零基础起步：** 补当前题目需要的符号、术语和基础操作，逐步撤去提示。
- **插问后返回：** 保存当前题目、具体步骤和嵌套追问的返回位置。
- **保存与恢复：** 材料整理进度和学生掌握记录分别保存，支持跨会话续学。
- **解答核验与复习：** 要求具体核验依据，用独立练习、混合题和后续回测记录掌握情况。

支持不同课程。考试时间、目标分数和每日学习时间为可选输入；没有提供时按前置知识、材料证据和学习表现推进。

## 使用

将整个仓库放入目标 agent 支持的 skill 目录，或通过其安装机制导入。入口是 [SKILL.md](SKILL.md)，`references/` 和 `scripts/` 要一起保留。`agents/openai.yaml` 是可选界面元数据。

在已加载 skill 的会话中输入：

> 使用 $exam-study 帮我复习高等数学。我基本没听过课，照片在【实际文件夹路径】。请分批整理，保存题库和教学断点；我插问时保留返回原题的具体步骤。

仅支持聊天附件时，可以分批上传照片，让 agent 输出累计清单和可迁移的进度包。

续学时输入：

> 使用 $exam-study 继续【课程工作目录】的学习。先读取 progress.json，核对当前题目、待解决支线和下一步，再继续。

## 可选本地工具

需要 Python 3.8+，运行时仅使用标准库。每门课程使用独立目录，学生数据不要写入 skill 安装目录。

```sh
python3 scripts/study_state.py init /path/to/course --course "高等数学"
python3 scripts/study_state.py ingest /path/to/course /path/to/photos
python3 scripts/study_state.py next /path/to/course --limit 8
python3 scripts/study_state.py status /path/to/course
```

工具会复制原材料并清点文件，按 SHA-256 合并字节完全相同的文件。它不执行 OCR，不自动识别拍摄角度不同的重复照片，也不自动验证解答。

题库保存为 `library.json`，教学主线保存为 `progress.json`。字段、补丁命令、备份和迁移规则见 [状态与续作](references/state.md)。没有代码能力时，agent 可以手动维护相同的数据约定。

## 验证范围

```sh
python3 -m unittest discover -s tests -v
```

22 项自动测试覆盖分批导入、精确文件去重、嵌套追问返回、跨进程恢复、版本冲突保护、掌握证据约束、原题修正后的关联失效和目录迁移。

测试使用合成图片与结构化案例。真实试卷识别准确率、解答准确率和学习效果尚待试跑；结构校验不证明解答正确。skill 无法突破平台附件上限，续学也依赖可访问的状态记录及必要原图。

## 文件导航

| 文件 | 用途 |
|---|---|
| [SKILL.md](SKILL.md) | agent 入口与工作流程 |
| [材料入库](references/intake.md) | 照片清点、拼题、去重与覆盖对账 |
| [教学与主线](references/teaching.md) | 做题卡、插问、掌握证据与记忆复习 |
| [解答核验](references/verification.md) | 解答检查、题型确认与验证题处理 |
| [状态与续作](references/state.md) | 字段结构、工具命令与恢复约定 |
| [状态工具](scripts/study_state.py) | 可选的本地文件与状态操作 |
