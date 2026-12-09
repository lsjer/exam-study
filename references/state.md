# 状态文件、命令和迁移

## 文件边界

每门课程一个独立工作目录，skill 安装目录只保存可复用指令与工具。

```text
<course-dir>/
├── materials/       原图、PDF 的副本；导入不改变原文件
├── library.json     材料、题库、分类、试卷与范围
├── progress.json    当前主线、支线、证据和复习队列
├── library.json.bak 最近一次写入前的完整题库
└── progress.json.bak 最近一次写入前的完整进度
```

初始化后的 `workspace_id` 绑定课程数据，稳定 ID 不随重排改变。`library.revision` 与 `progress.revision` 分别计数。材料、题目与题型各用固定 ID；题目另有 `content_revision`，由题干、来源、图表、小问或来源关系改变触发。

JSON 损坏时停止写入，检查 `.bak` 和实际材料，恢复前保留损坏文件。工具不会静默回退成旧进度或清空数据。备份只有上一版，不能代替完整历史备份。

## 最小字段

`library.json` 顶层为 `schema_version: 1`、`workspace_id`、`course`、`revision`、`scope`，以及按 ID 索引的 `sources / questions / topics / papers` 对象。

| 对象 | 关键字段 |
|---|---|
| source | `id, path/attachment_ref, aliases, status, paper_id, page_label, visible_numbers, issues, coverage_note`；本地导入另存 `sha256` |
| paper | `id, label, year, completeness, evidence`；无法确认的年份为空 |
| question | `id, revision, content_revision, origin, statement, subquestions, assets, source_refs, extraction_status, issues, knowledge_tags, method_tags, type_ids, visibility, solution` |
| topic | `id, label, prerequisites, status, card, question_dependencies`；可另存易混卡、练习号和记忆点 |
| scope | `deadline, priorities, coverage`；另可记录考纲、老师重点及对应来源 |

`source.status` 为 `pending / inspected / partial / complete / blocked / excluded`。除 pending 和 inspected 外，必须写明 `coverage_note`。`complete` 要有关联题目；封面、空白、答案页或考纲用 `excluded` 说明「无需提取试题」，并仍可由范围或答案记录引用。`excluded` 不表示文件被删除。

`source_refs` 示例：`[{"source_id":"S-实际编号","locator":"第 2 页上半部，第 3 题；图在下半部"}]`。PDF 要定位到页，图表记录区域。路径统一使用工作目录内的相对路径；聊天附件另存 `attachment_ref`，不能伪造本地文件路径。

题目 `origin` 通常为 `past_paper / course_material / generated`。生成题要记录 `parent_question_ids` 和 `parent_question_revisions`，并标注生成来源；它们没有原卷出处，不虚构 `source_refs`。

`solution` 字段见 [解答核验](verification.md)。做题卡依赖记录格式：`[{"question_id":"Q001","question_revision":1}]`。修改原题或解答后需要重新检查依赖卡；更新依赖版本只能发生在实际重查之后。

`progress.json` 包含：

- `schema_version, workspace_id, revision, session_id, mode`。
- `current`：主线游标，含 `topic_id, question_id, question_revision, objective, step, next_action`；基础模块允许题号为空。
- `branches`：有序支线栈，最后一项是当前支线。
- `route`：题型顺序、状态和排序理由；材料不全标为暂定。
- `mastery`：按题型保存等级及证据。
- `review_queue`：题型、复习任务、日期或事件触发条件。
- `parked`：因学生明确切换任务而暂存的旧主线及支线。
- `last_action, updated_at`：最后实际完成的事及保存时点。

`session_id` 表示真实学习环节，不因一次工具调用自动更新。掌握证据保存 `question_id, question_revision, hints, answer_seen, kind, result, method_hidden, session_id, at, observation`。延迟证据另存 `delayed: true, delay_note`，写清间隔依据。记录学生表现，不编造时间或作答。

## 工具命令

工具只需 Python 3.8+ 标准库。下文 `<skill-dir>` 和 `<course-dir>` 都要替换为实际路径；路径含空格时加引号。命令输出是机器可读 JSON。

```text
python3 <skill-dir>/scripts/study_state.py init <course-dir> --course "高等数学"
python3 <skill-dir>/scripts/study_state.py ingest <course-dir> <photos-dir> <another-file.pdf>
python3 <skill-dir>/scripts/study_state.py next <course-dir> --phase inspect --limit 8
python3 <skill-dir>/scripts/study_state.py next <course-dir> --phase extract --limit 8
python3 <skill-dir>/scripts/study_state.py show <course-dir> questions --id Q001
python3 <skill-dir>/scripts/study_state.py status <course-dir>
python3 <skill-dir>/scripts/study_state.py audit <course-dir>
```

导入递归扫描输入目录，只复制支持的图像与 PDF，不解压、不 OCR、不转码。完全相同文件通过 SHA-256 合并，原文件名保存在 aliases；拍摄角度不同的重复页仍需内容判断。HEIC 等格式的登记不保证 agent 能解码。

`next` 给待查看路径和分组线索，不能保证自动排好完整试卷；跨页题要手动追加相邻材料，blocked 材料需单独查询处理。目录不能递归导入自己，以免材料副本被再次扫描。

### 更新题库

先 `status` 获取工作目录 ID 与题库版本，把补丁写入工作目录中的临时 JSON，再执行：

```text
python3 <skill-dir>/scripts/study_state.py apply <course-dir> --input <patch.json> --expect-revision 1
```

补丁示意；实际材料号、工作目录 ID 和已读题干必须替换为真实值：

```json
{
  "workspace_id": "实际工作目录ID",
  "questions": {
    "Q001": {
      "origin": "past_paper",
      "statement": "解方程 x² = 4。",
      "source_refs": [{"source_id":"实际材料号","locator":"上半部第 1 题"}],
      "extraction_status": "confirmed",
      "solution": {
        "based_on_content_revision": 1,
        "status": "checked",
        "text": "在实数范围内，x²−4=(x−2)(x+2)=0，因此 x=2 或 x=−2。",
        "checks": [{"method":"代回与因式分解","outcome":"pass","evidence":"两候选值平方均为4；因式分解说明无其他实根。"}],
        "limitations": []
      }
    }
  },
  "sources": {
    "实际材料号": {"status":"complete","coverage_note":"整张图仅有第1题，题干与边缘已核对。"}
  }
}
```

按记录 ID 合并字段，未提交的记录保留；同一记录内的数组和嵌套对象整体替换。不要提交 `id / revision / content_revision`，工具自动管理。修改题干而不提交确认状态时会转为 `needs_confirmation`；旧解答保留但版本失效。不能仅改版本号来消除警告。

### 保存主线与支线

```text
python3 <skill-dir>/scripts/study_state.py checkpoint <course-dir> --input <checkpoint.json> --expect-revision 0
```

示例中的题型和题目必须已在题库中存在：

```json
{
  "workspace_id": "实际工作目录ID",
  "mode": "learning",
  "current": {
    "topic_id": "T001",
    "question_id": "Q001",
    "question_revision": 1,
    "objective": "独立解出这类方程",
    "step": "将 x²−4 因式分解",
    "next_action": "让学生补出两个因式"
  },
  "branches": [
    {
      "id": "B001",
      "question": "为什么移到左边会变成减4？",
      "next_action": "用等式两边同时减4解释，再让学生补一步",
      "return_to": {
        "kind": "main",
        "cursor": {
          "topic_id": "T001",
          "question_id": "Q001",
          "question_revision": 1,
          "objective": "独立解出这类方程",
          "step": "将 x²−4 因式分解",
          "next_action": "让学生补出两个因式"
        }
      }
    }
  ],
  "last_action": "学生追问移项，保存主线并展开支线；原题尚未完成"
}
```

第一层返回点必须完整匹配当前主线。嵌套支线的 `return_to` 为 `{"kind":"branch","branch_id":"B001","step":"父支线中的准确步骤"}`。关闭支线时从栈顶移除，恢复相应下一步；不要仅因为解释过就删掉尚未解决的障碍。

`checkpoint` 只替换已提交的顶层字段，`mastery` 按题型 ID 合并；单个题型的完整记录及证据数组会替换，所以追加证据前必须保留旧记录。学习主线明确切换时，把旧 current 与 branches 放入 parked，再更新 current 并清空活动支线。

## 错误与恢复

- 返回码 `0`：命令完成。`audit` 的 `2`：有需检查的警告。`1`：输入、结构或文件错误，未完成所要求的状态提交；导入失败可能留下未登记的副本，可在核查后重试。
- 版本不匹配：重新读取实际状态，再调整补丁；不强制覆盖。
- `stale_solution / stale_card / stale_cursor / stale_evidence / stale_generated`：关联版本已变，暂停使用相应结论并重查。历史证据保留，但不能继续当作当前有效掌握证据。
- `unready_example`：示范题尚未满足当前核验条件。
- `missing_source`：副本缺失，恢复真实原图，不生成一张“近似原图”替代。

工具的校验只能发现已编码的结构、引用和证据字段问题，不证明 OCR 正确、解法正确、学生真的作答或教学一定不会偏离。agent 必须在教学前实际读取状态，并处理相关警告。

## 无文件工具时的进度包

沿用相同逻辑字段，输出结构化文本，分为：

1. **随身断点：** 课程、稳定工作目录标识、当前题和题干摘要、具体步骤、支线及返回点、下一动作、材料累计状态、所需附件号。
2. **题库分片：** 材料清单、题目与来源、题型、核验和证据记录，按稳定分片号保存。

体量小可以合为一个 JSON；体量大不要每轮重发完整题库。只有手里确实持有对应历史分片时才声称能完整续作；缺片时保留已有断点并请求必要内容，不猜测。新会话先载入随身断点，再按需载入题库分片或补传原图。

分批结束、主线切换和结束学习时主动输出更新后的随身断点。照片仍留在旧会话时，题库文字可续用，但图表核验可能需要原图重新上传。
