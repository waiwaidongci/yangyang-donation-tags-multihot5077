# 社区衣物捐赠成包匹配

菱湾社区互助站两处捐赠点和五名成包志愿者的纯后端工作流。接受捐赠时逐件打暖层、易穿脱、带帽等纸签，领用单可同时有多个必需特征。手工按首个标签找货会漏查辅标签，常用标签和临时标签混杂，先挑单也可能抢走后一单唯一合适的衣物。交接固定顺序的多标签位图、词表覆盖及按装包人数和库存稀缺度安排的一件对一单取货表。

## 本机启动

```bash
cp .env.example .env
python3 -c 'import pathlib,secrets; p=pathlib.Path(".env"); s=p.read_text(); p.write_text(s.replace("replace-with-a-random-string-of-32-or-more-characters",secrets.token_hex(32))); p.chmod(0o600)'
docker compose up -d --build --wait
curl --fail http://127.0.0.1:18300/healthz
curl --fail http://127.0.0.1:18300/api/workflow
```

直接访问 API 使用端口 19300，通过网关使用 18300，PostgreSQL 映射至 17800。所有对外端口绑定到回环地址。`/openapi.json` 提供请求与响应结构。Redis、PostgreSQL、API、后台作业和 Nginx 网关各自带健康检查。

首次启动会按 `SEED_DEMO=true` 准备 `lingwan-donation-bundles-s24.json` 的合成观测及三种角色。可在容器里执行 `docker compose exec -T backend python -m scripts.seed_demo` 重跑装载。密码 `Local-donation-2026!` 仅供本地演示。非演示部署应设置独立的 `JWT_SECRET` 和 `POSTGRES_PASSWORD`，禁用 `SEED_DEMO`，并按部署环境配置 TLS。手工清理使用 `docker compose down`。只有明确要清除本地数据时才加 `-v`。

| 用户 | 角色权限 |
|---|---|
| analyst | 导入观测、提交计算、浏览并下载已发布产物 |
| reviewer | 审核门槛、记录最终结论、读取审计、下载已发布产物 |
| reader | 查看观测、运行摘要和已发布产物 |

## 按班次交接

1. 分析员在 08:30 从 `POST /api/auth/login` 获得令牌。
2. 值班员通过 `GET /api/clothing-bundle-cards` 定位 `lingwan-donation-bundles-s24.json`。自有批次通过 `POST /api/clothing-bundle-cards` 以名称和 JSON 行导入。
3. 通过 `POST /api/runs` 提交 `dataset_id` 及可选 `parameters`。重复请求复用 `Idempotency-Key`。
4. 运行从 `queued` 进入 `running`，最终保存 `succeeded` 或 `failed`。使用 `GET /api/runs/{id}` 获取结果。该结果的 `handoff.review_ids` 列出待复核项。
5. 审核员检查 多标签指示编码（MultiLabelBinarizer） 指标 `catalog_tag_coverage`。门槛为 ≥ 0.95，低质量输出只能拒绝。
6. 审核员向 `PUT /api/runs/{id}/review` 写入 `approve` 或 `reject` 及说明。
7. 下游从 `GET /api/runs/{id}/release` 取带输入 SHA-256 的发布清单，并从同前缀的 `release.csv` 获取观测级或特征级交付。

登录请求样例

```bash
curl --fail http://127.0.0.1:18300/api/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"username":"analyst","password":"Local-donation-2026!"}'
```

后续请求需提供 `Authorization: Bearer <access_token>`。读接口使用 `limit`、`offset` 分页。数据名称在同一工程内唯一，重复上传相同内容返回同一批次 ID。

## 容量约束交接

审批通过后，`GET /api/runs/{id}/release/textile-package-pairings?capacity=5` 生成本班次计划。
容量接受 0–500 的整数。容量为 0 时交接项为空，同时保留本批的需求摘要。下游可用返回的输入 SHA-256 定位源批次。

使用 item 和 request 两类卡片。点号分隔签片属性，none 代表没有属性。单张卡的属性字段限 512 个字符。词表只从库存卡采样，达到最低支持次数的属性按字典序排列；请求和库存都由 MultiLabelBinarizer 转为同一条 0/1 位串。每张卡片内的重复属性只计一次。逐卡逆变换核对已知标签，目录覆盖率用已编码的标签指派数除以总标签指派数。未收录的属性单列并交人工核对。每批目录最多支持 64 个词，超过时归并历史纸签再装包。

每个名额代表拣一件衣物并装入一个领用包。匹配同时检查尺码、全部必需属性和库存唯一性。请求依优先级、可选库存数、等待天数处理。新单没有空闲库存时搜寻增广路径，允许给已排定的请求换一件同样符合的衣物，以保留已承诺请求并尽量多配。计划给出取货点、交接点、没有候选库存的单、缺标签定义的单和未分配单。

## 词表版本、纸签停用与重算

词表是顺序固定、最多 64 个词位的目录，各站按自己持有的版本读位图。`backend/src/domain/versions.py` 承载全部纯规则：

1. 各站拿到位图后按固定词位读，目录上限 64 位，超过 64 位返回 `catalog_over_capacity`，先暂缓并归并纸签，不静默读断。
2. 新一批词表只从达到 `min_stock_support` 库存支持门槛的纸签中选词。
3. 发放前按站点核算 `catalog_tag_coverage`，每个站点都必须 ≥ 0.95；不达标时审核员无法发放，分析员的提案会带 `eligible=false` 和逐站覆盖率。
4. 在仍持有旧批的站点全部确认整批停用前，旧批占用的词位冻结，新批不能改这些词位的含义，新词只能追加或填入已释放的位置；在满足冻结与容量的方案中保留旧词位指派最多的一套。
5. 停用记录分两级：`tag` 为空表示整批停用，所有持有站都确认后才释放词位；带 `tag` 表示只停用该站该批的一个标签，掩码仅影响注明站点，词位不释放、含义不改。
6. 晚到的停用记录只对注明的 `station` 和 `version` 生效，其他站点和批次照旧。
7. 并发审核按已生效词位重新选词；容量排不下的请求进 `deferred_until_capacity_ids` 暂缓，收到停用确认后可调用重算接口按当前掩码重排。
8. 旧批始终用发放时的词表回读；运行可通过 `catalog_version` 固定词表，发布清单回带该版本，重算据此选掩码。

| 接口 | 角色 | 作用 |
|---|---|---|
| `POST /api/catalogs/proposals` | analyst | 基于数据集和支持门槛给出下一版词表、冻结词位与逐站覆盖率，不落库 |
| `POST /api/catalogs/versions` | reviewer | 校验 95% 门槛后发放新版本，并登记各站持有 |
| `POST /api/catalogs/deactivations` | reviewer | 登记按站点/批次（可带单个标签）的停用确认 |
| `GET /api/catalogs` | 任意登录用户 | 查看全部版本、站点持有和停用记录 |
| `POST /api/catalogs/runs/{id}/replan?capacity=N` | reviewer | 对已发布运行按当前停用掩码重算取货表 |

提交运行时可选 `"catalog_version": 1` 固定到某个已发放词表；不传则按本批库存重新拟合词表（原行为）。停用标签只在库存侧按站点移除该供给，请求仍保留该必需特征，因此受影响的请求会进入无候选库存列表而不是被错误满足。

样本为 120 件库存和 60 张领用单。检查签片乱序或重复不会改变位图、临时需求不会被当作无要求、一件衣物最多出现一次，以及零名额的待办和缺货状态。

## 观测与算法

每行均需提供批次内唯一的 `id`。范围、参数默认值和错误由 `/api/workflow` 与 API 共同约束。

| 字段 | 输入范围 |
|---|---|
| `kind` | 类别字符串 |
| `size_band` | 类别字符串 |
| `tags` | 类别字符串 |
| `queue_days` | 0–90 |
| `priority` | 0–3 |
| `location` | 类别字符串 |

调优字段为 `min_stock_support`。可查阅 `backend/src/domain/algorithm.py` 中的拟合、指标和导出字段。`fixture.py` 固定模拟数据随机种子，作业保存输入哈希及算法参数。演示数据用于验证代码和交接流程，门槛为该模拟团队的验收设置。

## 源码

- `backend/src/domain/` 定义观测、算法、复核门槛和样本；`versions.py` 负责词表版本、冻结词位、按站覆盖率和停用作用域，`handoff.py` 负责容量暂缓与停用重排。
- `backend/src/routes/`、`schemas/`、`services/`、`models/` 分别处理 HTTP、数据结构、业务和查询；词表相关接口集中在 `catalogs` 模块。
- `backend/src/worker.py` 执行后台任务。PostgreSQL 保存队列和领取租约，Redis 加速唤醒并执行请求配额。
- `backend/migrations/` 保存数据库约束。`002_catalog_versions.sql` 增加词表版本、站点持有和停用记录三张表。角色、作业状态及审核枚举同时见 `backend/src/enums.py`。
- `backend/tests/` 是不依赖数据库的纯领域规则测试，覆盖固定词位、冻结/释放、按站覆盖率、停用作用域和容量重算；在 `backend/` 执行 `python3 -m pytest`。

本地开发使用 Python 3.11.2，容器构建时验证补丁版本。安装 `backend/requirements.txt` 并设置 `DATABASE_URL`、`REDIS_URL`、`JWT_SECRET` 后，在 `backend/` 执行 `uvicorn src.app:app` 及 `python -m src.worker`。也可以直接通过 Compose 验证完整工作流。

License: MIT
