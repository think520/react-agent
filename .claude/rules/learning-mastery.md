---
paths:
  - "learning/**"
  - "quiz/**"
  - "service/learning_service.py"
  - "service/quiz_service.py"
  - "web/backend/routers/learning.py"
  - "web/backend/routers/quiz.py"
---

# 掌握度与练习复习约束（按路径加载）

> 详细契约见 `docs/ARCHITECTURE_AND_CONTRACTS.md` §4「练习和复习」与 `docs/QUESTION_BANK_DESIGN.md`。

- 掌握度只有一个读取口径：`learning/contract.py`（事实 `mastery_attempts`，估计 `engine` 纯函数，调度 SM-2 `next_review`）；库里的 `mastery.status` / `mastery.score` 只是历史快照，不得用于判断。
