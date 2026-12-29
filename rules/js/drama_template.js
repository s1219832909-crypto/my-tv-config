/**
 * drpy2 JS 规则模板（方案 C · 梯度 2）
 *
 * 使用说明：
 * 1. 需要同时把开源的 drpy2.min.js 放到本目录（rules/js/drpy2.min.js），
 *    或在 tv.json 的 api 字段指向一个稳定的远程 drpy2.min.js 地址。
 * 2. 用电脑浏览器按 F12 查看目标站的 DOM 结构，修改下面的 CSS 选择器即可。
 * 3. 若目标站使用常见 CMS 模板（如 mxpro / vfed / 首图），可直接用文末注释里的模板继承写法，仅需改 5 行。
 */

var rule = {
  title: '示例剧集站(请替换为真实站点)',
  host: 'https://www.example.com',
  url: '/vodshow/fyclass--------fypage---.html',
  searchUrl: '/vodsearch/**----------fypage---.html',
  searchable: 2,
  quickSearch: 1,
  filterable: 0,
  headers: {
    'User-Agent': 'PC_UA'
  },
  timeout: 8000,
  class_name: '电视剧&电影&动漫&综艺',
  class_url: '2&1&4&3',
  play_parse: true,
  // 留空 '' 默认走播放器嗅探；若需自己解密直链，可写 js: 代码返回最终 URL
  lazy: '',
  limit: 6,
  double: false,
  // 一级列表：列表项;标题;图片;副标题;详情链接
  一级: '.module-item;a&&title;img&&data-original;.module-item-note&&Text;a&&href',
  // 二级详情与播放列表
  二级: {
    title: 'h1&&Text;.tag-link&&Text',
    img: '.module-item-pic img&&data-original',
    desc: '.video-info-items:eq(2)&&Text',
    content: '.video-info-content&&Text',
    tabs: '.module-tab-item span',
    lists: '.module-play-list:eq(#id) a'
  },
  // 写 '*' 表示直接复用“一级”规则
  搜索: '*'
};

/*
// ========== 极简写法：模板继承示例 ==========
// 如果目标站点是标准 mxpro 模板，把上面的 var rule 替换成下面几行即可：
var rule = Object.assign(muban.mxpro, {
  title: '极简继承剧集站',
  host: 'https://www.example.com',
  url: '/vodshow/fyclass--------fypage---.html',
  class_name: '电视剧&电影&动漫',
  class_url: '2&1&4'
});
*/
