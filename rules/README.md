# 方案 C：Spider / 规则层编写速查

本目录存放你自己编写或微调的爬虫规则，全部与播放器（FongMi/TV）彻底解耦，改完纯文本提交到仓库即可在电视端热更新。

---

## 梯度 1：XBPQ 规则（`rules/xbpq/*.json`）

- **前提**：`tv.json` 的顶层 `spider`（或该站点的 `jar`）需指向包含 `csp_XBPQ` 引擎的开源 `spider.jar`。
- **语法核心**：`"左边界&&右边界"`，引擎会截取网页源码中位于左边界与右边界之间的文本。
- **排错顺序**：
  1. 先写好 `主页url`、`分类url`、`分类`（格式：`名称$ID#名称2$ID2`）；
  2. 再写 `数组`、`标题`、`图片`、`链接`，确认列表能出海报卡片；
  3. 最后补 `线路数组`、`播放数组`、`播放列表`、`播放标题`、`播放链接`。
- **注意**：JSON 文件中**不能写 `//` 注释**，写完后双击根目录的 `4_校验配置并生成MD5.bat` 检查语法。

---

## 梯度 2：drpy2 JS 规则（`rules/js/*.js`）

- **前提**：把社区通用的 `drpy2.min.js` 放在 `rules/js/drpy2.min.js`（或在 `tv.json` 中指向远程 `drpy2.min.js`）。
- **语法核心**：`一级` 用分号隔开 5 段：`列表选择器;标题;图片;副标题;链接`，支持标准 CSS 选择器 + `&&属性名`（如 `img&&data-original`、`a&&Text`）。
- **调试建议**：先在手机装一个 FongMi 手机版（`mobile` APK）或电脑浏览器 F12 核对选择器，调通后再提交到 GitHub，电视直接刷新即可。

---

## 梯度 3：Java Spider（云端编译 `spider.jar`）

仅在需要深度对接网盘 API（夸克/阿里/115/UC Token 刷新、秒传、原画直链）或强加密接口时才需要。

- 核心接口为继承 `com.github.catvod.spider.Spider`，实现 5 个方法：
  1. `homeContent`（首页分类与推荐）
  2. `categoryContent`（分类翻页与筛选）
  3. `detailContent`（详情与选集）
  4. `searchContent`（搜索）
  5. `playerContent`（播放直链、Header、字幕）
- **无需本地装 Android SDK**：基于开源基座（如 `FongMi/CatVodSpider`）配置 GitHub Actions，push 代码后由云端 `javac` + `d8` 自动产出 `spider.jar`，再放进本仓库 `jar/` 目录并运行 `check_config.py --update-md5` 自动回填 MD5。
