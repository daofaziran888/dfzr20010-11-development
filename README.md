# 体育赛事编排调度服务

赛程主管、裁判组和代表队通过调度服务管理比赛项目、场次编排、成绩录入和排名计算，确保每个赛项的赛程不冲突、成绩可溯源。

运行 `make setup` 安装依赖，`make run` 启动服务。OpenAPI 规范位于 `/openapi.json`，交互式接口文档位于 `/docs`。运行 `make test` 检查服务契约。

```sh
curl http://127.0.0.1:8000/api/health
curl -X POST http://127.0.0.1:8000/api/dispatch/jobs -H 'Content-Type: application/json' -d '{"reference":"RADIO-017","message":"发送排期"}'
curl -X POST http://127.0.0.1:8000/api/dispatch/claim -H 'Content-Type: application/json' -d '{"worker":"node-01"}'
curl http://127.0.0.1:8000/api/dispatch/jobs
```

用领取响应中的 `id` 与 `token` 向 `POST /api/dispatch/jobs/{id}/ack` 发送完成回执。租约有效期为 60 秒。重复投递相同编号及内容会返回原记录，编号冲突或租约失效返回 HTTP 409。数据保存在 `backend/runtime/`。`POST /api/intake/{模块}` 按各模块的字段契约登记资料。

## 申诉代理与材料补交

申诉的代理资格按「代表队 + 具体场次」签发，不能按赛项共用。相关模块：

- `protest_delegation`：申诉代理委托。登记时校验代表队名册、场次与委托人/受托人；
  同一场次只保留一份当前授权，撤权后可用 `承接委托` 签发接续委托。
- `protest_receipt`：申诉受理回执。一个申诉案件只签发一份可用回执，
  申诉仲裁或撤回后自动关闭。
- `protest_material`：申诉材料。送达、受理与补交都挂原申诉案件，不另立案。

```sh
# 领队授权甲办理某一场次的争议
curl -X POST http://127.0.0.1:8000/api/protest_delegation \
  -H 'Content-Type: application/json' \
  -d '{"values":{"代表队":"北京队","争议场次":"1","受托人":"甲","委托人":"刘领队"}}'

# 领队撤回授权，并让乙接续原争议
curl -X POST http://127.0.0.1:8000/api/protest_delegation/1/actions \
  -H 'Content-Type: application/json' -d '{"action":"撤回委托"}'
curl -X POST http://127.0.0.1:8000/api/protest_delegation \
  -H 'Content-Type: application/json' \
  -d '{"values":{"代表队":"北京队","争议场次":"1","受托人":"乙","委托人":"刘领队","承接委托":"1"}}'

# 乙补交材料：复用原申诉的受理回执，材料直接入卷
curl -X POST http://127.0.0.1:8000/api/protest/1/materials \
  -H 'Content-Type: application/json' \
  -d '{"发送人":"乙","委托编号":"2","回执编号":"RCPT-0001","材料名称":"现场视频","材料摘要":"video-1"}'

# 仲裁员查看实际可消费的材料，以及原件是否需要新代理补签
curl http://127.0.0.1:8000/api/protest/1/arbitration-materials
```

补交接口会复核关联申诉受理回执是否仍可用、提交人是否属于当前有效委托，
越权材料不会入卷；同一案件同一份材料只保留一份在卷记录，旧代理与新代理
同时提交也只形成一份可被仲裁消费的材料。

