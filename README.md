# 色词 Stroop 表现效能学习任务

[![Stroop CI](https://github.com/EVC-Lab/stroop-efficacy-learning/actions/workflows/ci.yml/badge.svg?branch=main&event=push)](https://github.com/EVC-Lab/stroop-efficacy-learning/actions/workflows/ci.yml)
[![Codecov 覆盖率](https://codecov.io/gh/EVC-Lab/stroop-efficacy-learning/branch/main/graph/badge.svg)](https://app.codecov.io/gh/EVC-Lab/stroop-efficacy-learning)
[![项目阶段：预实验准备](https://img.shields.io/badge/%E9%A1%B9%E7%9B%AE%E9%98%B6%E6%AE%B5-%E9%A2%84%E5%AE%9E%E9%AA%8C%E5%87%86%E5%A4%87-orange)](https://github.com/EVC-Lab/stroop-efficacy-learning/issues/7)
[![程序包下载](https://img.shields.io/github/v/release/EVC-Lab/stroop-efficacy-learning?include_prereleases)](https://github.com/EVC-Lab/stroop-efficacy-learning/releases)
[![PolyForm Noncommercial 1.0.0](https://img.shields.io/badge/license-PolyForm%20Noncommercial%201.0.0-blue)](LICENSE)

这是一个基于 PsychoPy 的中文行为实验，研究人们如何学会判断自己的表现能在多大程度上决定得分。正式任务中，参与者在限时区段内判断字色；区段结束后，程序显示积分和来源（按表现计分或随机计分）。部分区段还会请参与者判断得分有多依赖表现，或估计获得积分的频率。

本项目沿用 [Grahek 等（2023）研究二](https://doi.org/10.1093/cercor/bhac215)的定长区段与反馈设计，将水果图词干扰任务改为中文色词 Stroop。

## 下载

从 [GitHub Releases](https://github.com/EVC-Lab/stroop-efficacy-learning/releases) 选择对应操作系统和处理器的附件。程序包分 Windows x64、Linux x64、macOS Intel 和 macOS Apple Silicon 四种平台。

正式采集前，请在 [#7 验收记录](https://github.com/EVC-Lab/stroop-efficacy-learning/issues/7) 确认已锁定的正式版本。

- **完整 Bundle**：自带运行环境。没有可用的 PsychoPy 环境，或需要离线部署时，优先选这一版。
- **Local PsychoPy 轻量版**：使用本机已有的兼容 PsychoPy 环境。附件名含 `-local-psychopy`。

同一版本的两种包运行同一套实验，行为 CSV 可按同一份[数据字典](docs/behavior-data-dictionary.md)分析。

## 文档

- [实验员操作单](docs/operator-guide.md)：演练、登记、采集、备份和换机。
- [行为数据与分析](docs/behavior-analysis.md) · [中英数据字典](docs/behavior-data-dictionary.md)：输出文件、合表与分析口径。
- [程序包发布说明](docs/package-release.md) · [版本记录](CHANGELOG.md)：安装环境、文件校验和版本变更。
- [预实验验收清单](docs/pretest-release-checklist.md)：采集设备核对和正式版锁定。

## 许可

软件源代码及由其构建的可执行程序采用 [PolyForm Noncommercial License 1.0.0](LICENSE)。该许可允许非商业使用、修改和再分发，并单列教育机构、公共研究机构等组织的使用条款；不属于 OSI 定义的开源许可。说明文档、研究材料和图片不在此许可范围内。
