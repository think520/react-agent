# Third-Party Notices

Bobodan（波波蛋）以 Apache-2.0 发布（见根目录 `LICENSE`）。本项目运行时依赖以下第三方组件，各组件版权归其作者所有，并遵循各自许可证条款。

> 维护纪律：任何依赖的增删都必须同步更新本清单。无法确认再分发许可的资产不得进入发布安装包。首次发布前必须重新执行完整许可证审计（`scripts/check_licenses.py`、`scripts/generate_sbom.py` 与 `npm` 许可审计）并核对此处记录。

## Python 运行时依赖

| 包 | 版本基线 | 许可证 |
|---|---|---|
| fastapi | >=0.115 | MIT |
| uvicorn | >=0.30 | BSD-3-Clause |
| httpx[socks] | >=0.27 | BSD-3-Clause |
| socksio（`httpx[socks]` SOCKS 代理依赖） | ==1.* | BSD-3-Clause |
| pydantic（fastapi 传递依赖） | — | MIT |
| starlette（fastapi 传递依赖） | — | BSD-3-Clause |
| python-dotenv | >=1.0 | BSD-3-Clause |
| PyYAML | >=6.0 | MIT |
| pypdf | >=4.0 | BSD-3-Clause |
| python-docx | >=1.1 | MIT |
| python-pptx | >=1.0 | MIT |
| python-multipart | >=0.0.9 | Apache-2.0 |
| qdrant-client | >=1.12 | Apache-2.0 |
| mcp（可选扩展，已拆至 `requirements-mcp.txt`，非桌面首发运行时） | >=1.0,<2 | MIT |

依赖锁定与审计：运行时依赖版本锁定见 `requirements.lock`（不含可选 `mcp` 与开发工具）；原 CLI 依赖 `prompt_toolkit` 与 `rich` 已随 2026-12-25 CLI REPL 退役移除。

## npm 前端依赖

| 包 | 许可证 |
|---|---|
| react / react-dom | MIT |
| react-router-dom | MIT |
| react-markdown / remark-gfm | MIT |
| katex / rehype-katex / remark-math | MIT |
| zustand | MIT |
| sigma / graphology / graphology-layout-forceatlas2 | MIT |
| lucide-react | ISC |
| vite / vitest / tailwindcss / eslint / jsdom | MIT |
| typescript / @playwright/test | Apache-2.0 |

## 字体与品牌资源

| 资产 | 位置 | 许可证 / 状态 |
|---|---|---|
| Luo（LXGW WenKai Screen 衍生） | `web/frontend/public/assets/fonts/Luo-*` | SIL OFL 1.1（附 `Luo-LICENSE.txt`） |
| LXGW WenKai（霞鹜文楷 Regular + Bold） | `web/frontend/public/assets/fonts/lxgw-wenkai/` | SIL OFL 1.1（附 `OFL.txt`，默认开源阅读字体） |
| Noto Serif SC（思源宋体） | `web/frontend/public/assets/fonts/noto-serif-sc/` | SIL OFL 1.1（附 `OFL.txt`） |
| Bobodan 品牌形象（三花猫插画、Logo） | `docs/assets/brand/`、前端资源 | 本项目原创资产 |
| `@lobehub/icons`（单色供应商 SVG 路径） | 前端供应商图标组件 | MIT |

> 合规记录（Wave C2）：无再分发授权的商业字体仓耳今楷（`kami-reading/`）已彻底移除；安装包仅包含 SIL OFL 1.1 开源字体（霞鹜文楷 + 思源宋体 + Luo），并支持用户在本机 `~/.bobodan/fonts/` 自行导入合规字体。

### 发布合规流水线

1. CI 与本地运行 `scripts/check_licenses.py` 阻止任何 GPL / AGPL 依赖或未授权字体重新进入发布包。
2. 使用 `scripts/generate_sbom.py` 生成 CycloneDX JSON SBOM（Python + npm 运行时组件）与 `SHA256SUMS.txt` 校验清单。
3. 桌面构建默认仅安装 `requirements.txt` / `requirements.lock`（不含可选 `requirements-mcp.txt`），并剔除冗余 KaTeX `.ttf` / `.woff` 字体（仅保留 `.woff2`）。

## 设计参考（不构成再分发）

- **Pi**（earendil-works/pi）：架构参考，未复制代码。
- **OpenHanako**（liliMozi/openhanako）：架构与交互参考；若未来直接复用其代码，须遵守 Apache-2.0 并保留必要声明。
- **nashsu/llm_wiki**：机制参考；GPL-3.0 代码未复制。
