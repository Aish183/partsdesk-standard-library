# PartsDesk · 开源标准物料库

原理图里的电阻从 10k 改成 47k，料号却还指向旧值？PartsDesk 按当前设计参数核对自用料号和规格，把同类器件排在一起，输出可追溯的设计 BOM。

**v0.3.0** 收录 1060 种物料、96 个品种、22 个 BOM 大类。支持嘉立创 EDA 专业版、CSV、TSV、JSON 网表和可选的 XLSX 输入。可以和 [jlc-eda-pro 绘图技能](https://github.com/Aish183/jlc-eda-pro-skill) 搭配，命令行也能独立使用。

[下载物料表与 SQLite](https://github.com/Aish183/partsdesk-standard-library/releases/latest) · [浏览物料](catalog/) · [电容默认值](rules/design_defaults.json) · [贡献一颗料或一个反例](CONTRIBUTING.md)

## 这块板不用 0201

在专业版选择「记住策略 · 通用研发 · 最小 0402」，下次打开仍然生效。现有封装冲突单列，已验证的同项目物料优先复用。离线也可以运行 `python3 -B scripts/normalize_design.py examples/project.csv`。[配置与示例结果](PROJECTS.md)

## 试跑一次

下载并解压源码，在仓库根目录运行。需要 Python 3.9 或更新版，Windows 可将 python3 换成 py -3，并使用 UTF-8 模式。读取 XLSX 另需 openpyxl。

```sh
python3 -B scripts/normalize_design.py examples/demo.csv
```

打开终端打印的输出目录，对照 [示例输入](examples/demo.csv) 查看变更对照、设计 BOM、待核清单和分组确认表。

| 位号 | 输入 | 预期结果 |
|---|---|---|
| R1、R2 | 47k，0402，R1 还留着旧 10k 料号 | 合并为 R.0402.47K.1P，47kΩ 0402 ±1%，实装 2 |
| R3 | 同上，标为 DNP | 另列，实装 0 |
| C1 | 100nF，0402 | 通用默认 100nF 0402 ±10% 16V X7R |
| C2 | 100nF 50V，0402 | 保留 50V 要求，等待补充精度和介质 |
| R4 | 10k，0201 | R.0201.10K.1P，工艺提示为「0201 需 SMT 贴装」 |

已明确 0201 时正常关联。预览、变更对照和设计 BOM 提示 SMT，DNP 不计入贴装。0201 包括 61 种电阻、15 种电容和 1 种磁珠。100nF 0201 的设计默认值为 10V X5R ±10%，1µF 为 6.3V X5R ±20%。请核对电路耐压及降额。升级后请重新导入本机生成的扩展。

未指定封装仍按 0402、0603、0805 选取。项目指定最小 0402 时用 `--min-package 0402`，0201 会列为待核。01005 仍禁用。可加 `--min-package 0603`。已有封装不会自动更换。可加 `--defaults off` 关闭通用电容默认值。输入文件同名的 `.defaults.json` 可以按 [通用模板](rules/design_defaults.json) 覆盖本项目电容规则。若 Value 字段存在，请改这个字段，清空后不会回退到旧料号。

```sh
python3 -B scripts/normalize_design.py board.epro2 --copy
```

离线归档要求单个可解析的 epru 快照。只在新归档内回填已确认的 ERP_ID 和规格型号。原文件保持不变。含历史删除记录的工程可尝试下面的编辑器入口。

## 在专业版中使用

1. 在源码目录执行 `python3 -X utf8 -B eda/service.py`，保持窗口运行。只监听本机 127.0.0.1 的 18643 端口。程序在用户主目录的 PartsDesk-Community 下生成配对扩展。
2. 在专业版扩展管理器导入本机生成的 PartsDesk.eext，启用顶部菜单和外部交互。需要下载工程权限。不要分享个人扩展、密钥或工程快照。
3. 保存全部图页，先用工程副本试跑。打开「物料规范化（社区）」→「仅预览」，查看位号、待核项和变更对照。选择一键规范化后，确认才会写回。期间不要切换工程或编辑。
4. 在用户主目录的 PartsDesk-Community/BOM 中按原理图 UUID 找输出。preview 保存写前工程、设计 BOM 和差异。写回成功后按 verify 中的结果复核。取消或没有变化时只有 preview。中断可能已保存部分图页，可将写前备份导入为新工程对照。

工具会把当前工程快照交给本机服务处理，压缩包上限 64 MB。处理范围为当前原理图所有图页。写回字段为 ERP_ID、规格型号。若普通阻容旧显示名与旧库标称值一致，换号时同步显示名。存在冲突时请复核。工具生成的设计 BOM 不计入待核行，待核器件在原图里可能仍有旧属性。品牌、订货号和库存由使用者另行维护。

## 数据怎样维护

[电阻](catalog/R.jsonl)、[电容](catalog/C.jsonl)、[接口通信](catalog/COM.jsonl)等按 BOM 大类分文件，每行一条 JSON。提交文本记录，按 ERP_ID 排序。CSV 与 SQLite 按需生成，均可从同一版本重建。下面的导出目录需要尚不存在。

```sh
python3 -B scripts/catalog_io.py --export dist
python3 -B -m unittest discover -s tests
```

CSV 中的料号和封装列请按文本导入，以保留 0402 等前导零。SQLite 表名为 materials，主键为 ERP_ID，params 列是结构化参数的 JSON 文本。供应商映射建议在自己的库中通过 ERP_ID 做一对多关联。

## 使用边界

通用料号描述设计需求。未提供品牌替代、库存、引脚兼容性或可采购性保证。默认耐压、精度、介质和封装提示仍需按电路核对。发布前请检查实装数、待核表、网络连接和焊盘。用例覆盖合成输入和专业版 4.1.128 的本机接口回读，未覆盖所有客户端菜单和平台。

本仓库原创代码、文档和整理的数据按 [MIT 许可证](LICENSE) 发布。项目独立维护，与 EDA 软件厂商无隶属关系。
