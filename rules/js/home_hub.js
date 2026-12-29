import { Spider } from 'catvod';

const UA = 'Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1';
const REFERER = 'https://movie.douban.com/explore';
const PIC_REFERER = 'https://m.douban.com/';

const CATEGORIES = [
  { id: 'cn_tv',  name: '国产剧', endpoint: 'tv',    tags: ['华语', '电视剧'] },
  { id: 'us_tv',  name: '美剧',   endpoint: 'tv',    tags: ['欧美', '电视剧'] },
  { id: 'kr_tv',  name: '韩剧',   endpoint: 'tv',    tags: ['韩国', '电视剧'] },
  { id: 'jp_tv',  name: '日剧',   endpoint: 'tv',    tags: ['日本', '电视剧'] },
  { id: 'movie',  name: '电影',   endpoint: 'movie', tags: [] },
  { id: 'cn_ani', name: '国漫',   endpoint: 'tv',    tags: ['中国大陆', '动画'] },
  { id: 'jp_ani', name: '日漫',   endpoint: 'tv',    tags: ['日本', '动画'] },
  { id: 'show',   name: '综艺',   endpoint: 'tv',    tags: ['综艺'] }
];

const SORT_FILTER = {
  key: 'sort',
  name: '排序',
  value: [
    { n: '近期热播', v: 'U' },
    { n: '高分优先', v: 'S' },
    { n: '综合推荐', v: 'T' },
    { n: '最新上映', v: 'R' }
  ]
};

const YEAR_FILTER = {
  key: 'year',
  name: '年代',
  value: [
    { n: '全部', v: '' },
    { n: '2026', v: '2026' },
    { n: '2025', v: '2025' },
    { n: '2024', v: '2024' },
    { n: '2023', v: '2023' },
    { n: '2020年代', v: '2020年代' },
    { n: '2010年代', v: '2010年代' }
  ]
};

export default class HomeCategoryHub extends Spider {
  async init(extend) {
    this.extend = extend || '';
  }

  async fetchDouban(cat, pg = 1, sort = 'U', year = '') {
    const count = 20;
    const start = Math.max(0, (Number(pg) - 1) * count);
    const tagList = [...cat.tags];
    if (year) tagList.push(year);

    const qs = [
      'refresh=0',
      `start=${start}`,
      `count=${count}`,
      `selected_categories=${encodeURIComponent('{}')}`,
      'uncollect=false',
      `tags=${encodeURIComponent(tagList.join(','))}`,
      `sort=${encodeURIComponent(sort || 'U')}`
    ].join('&');

    const url = `https://m.douban.com/rexxar/api/v2/${cat.endpoint}/recommend?${qs}`;
    const data = await this.net.json(url, {
      headers: {
        'User-Agent': UA,
        'Referer': REFERER
      }
    });

    const rawItems = Array.isArray(data?.items) ? data.items : [];
    const list = [];
    for (const item of rawItems) {
      if (!item || !item.title) continue;
      if (item.type && item.type !== 'movie' && item.type !== 'tv') continue;
      const picRaw = item.pic?.normal || item.pic?.large || item.cover?.url || '';
      const pic = picRaw ? `${picRaw}@Referer=${PIC_REFERER}` : '';
      const score = Number(item.rating?.value || 0);
      const remarks = score > 0
        ? `⭐ ${score.toFixed(1)}`
        : (item.episodes_info || item.card_subtitle?.split('/')?.[0]?.trim() || '热播');
      list.push({
        vod_id: String(item.id || item.title),
        vod_name: String(item.title).trim(),
        vod_pic: pic,
        vod_remarks: String(remarks)
      });
    }

    const total = Number(data?.total || 200);
    return { list, total, count };
  }

  async homeContent(filter) {
    const classes = CATEGORIES.map(c => ({
      type_id: c.id,
      type_name: c.name
    }));

    const filters = {};
    for (const c of CATEGORIES) {
      filters[c.id] = [SORT_FILTER, YEAR_FILTER];
    }

    let list = [];
    try {
      const [tvRes, movieRes] = await Promise.all([
        this.fetchDouban(CATEGORIES[0], 1, 'U', ''),
        this.fetchDouban(CATEGORIES[4], 1, 'U', '')
      ]);
      list = [...tvRes.list.slice(0, 10), ...movieRes.list.slice(0, 10)];
    } catch (e) {
      this.log(`homeContent error: ${e}`);
    }

    return {
      class: classes,
      filters,
      list
    };
  }

  async homeVideoContent() {
    try {
      const res = await this.fetchDouban(CATEGORIES[0], 1, 'U', '');
      return { list: res.list };
    } catch (e) {
      return { list: [] };
    }
  }

  async categoryContent(tid, pg, filter, extend) {
    const cat = CATEGORIES.find(c => c.id === tid) || CATEGORIES[0];
    const pageNum = Math.max(1, Number(pg) || 1);
    const ext = (extend && typeof extend === 'object') ? extend : {};
    const sort = ext.sort || 'U';
    const year = ext.year || '';

    try {
      const { list, total, count } = await this.fetchDouban(cat, pageNum, sort, year);
      const pagecount = Math.max(1, Math.min(20, Math.ceil(total / count)));
      return {
        page: pageNum,
        pagecount,
        limit: count,
        total,
        list
      };
    } catch (e) {
      this.log(`categoryContent(${tid}) error: ${e}`);
      return { page: pageNum, pagecount: 1, limit: 20, total: 0, list: [] };
    }
  }

  async detailContent(ids) {
    return { list: [] };
  }

  async searchContent(key, quick, pg = '1') {
    return { list: [] };
  }

  async playerContent(flag, id, vipFlags) {
    return {};
  }
}
