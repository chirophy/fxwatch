# FX Watch 1.3.3 · 银行购汇监测

FX Watch 每 5 分钟读取广发、华夏、中国银行、工商银行、招商银行和中信银行的官方公开牌价，方便你比较购买美元、欧元、港币或日元时各家银行的现汇卖出价。

## 用 Docker 部署

启动 Docker，在终端运行下面这条命令。Docker 会在创建容器前检查并拉取最新镜像。已运行的容器不会随标签更新自动升级。无需下载源码包或单独执行 `docker pull`。

```sh
docker run --pull=always -d --name fxwatch --restart unless-stopped --stop-timeout 90 -p 8099:8099 -v fxwatch-data:/data chirophy/fxwatch:latest
```

在浏览器打开 [本机看板](http://localhost:8099)。如果 Docker 运行在另一台机器上，将地址中的 `localhost` 换成那台机器的 IP。首次启动后，等首轮采集完成即可看到报价。

已有名为 `fxwatch` 的容器时，请按[升级说明](docs/docker.md#保留历史数据升级)操作，保留原数据卷。

## 查价与估算

在看板选择币种，查看各家银行的现汇卖出价。输入计划购买的外币金额，可以比较预计需要支付的人民币。看板每 30 秒刷新一次，支持查看最近 6 小时、24 小时或 7 天的走势，也可以导出历史 CSV 或 HTML 报告。

比较时留意报价时间和采集状态。至少有两家银行提供有效报价时，看板才会标出最低价。实际成交价以银行办理购汇时的报价为准。

## 日常使用

暂停采集和看板，再次使用时启动同一个容器即可。

```sh
docker stop fxwatch
```

```sh
docker start fxwatch
```

用以下命令查看运行日志和各银行的采集状态。

```sh
docker logs --tail 80 fxwatch
docker exec fxwatch python -m fxwatch --config /data/config.toml status
```

## 数据与备份

配置文件 `/data/config.toml` 和历史数据库都保存在 `fxwatch-data` 卷中。重建容器时挂载同一个卷，即可继续使用原有配置和历史记录。

容器运行时可以在线备份数据库。将下面两条命令中的 `backup-01.sqlite3` 换成本次备份的文件名，再依次执行。第二条命令将备份复制到当前目录。

```sh
docker exec fxwatch python -m fxwatch --config /data/config.toml backup --output /data/backup-01.sqlite3
docker cp fxwatch:/data/backup-01.sqlite3 ./backup-01.sqlite3
```

如需调整采集频率、目标价或开启 Telegram 提醒，可查阅[配置说明](docs/docker.md)和[价格比较与提醒规则](docs/rules.md)。
