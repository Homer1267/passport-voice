export interface HotwordItem {
  term: string;
  aliases: string[];
}

const SELF_CORRECTIONS: RegExp[] = [
  /([\u4e00-\u9fa5A-Za-z0-9]{1,8}?)[，,、\s]*(?:不对|不是|说错了|我说错了)[，,、\s]*(?:应该(?:是|改到)?|改到|改成|换成|是)\s*/g,
  /([\u4e00-\u9fa5A-Za-z0-9]{1,8}?)[，,、\s]*(?:算了|不用了)[，,、\s]*(?:还是(?:用|选|改|去)?|直接(?:用|改)?)\s*/g,
  /([\u4e00-\u9fa5A-Za-z0-9]{1,8}?)[，,、\s]*(?:哦不|哎不对|呃不对)[，,、\s]*/g,
];

const STANDALONE_FILLERS =
  /(?:^|(?<=[，,。！？!?;；：\s]))(?:嗯+|呃+|额+|啊+|哦+|嘛+|唉+|uh+|um+|erm+)(?=[，,。！？!?;；：\s]|$)/gi;
const PHRASE_FILLERS = /(?:^|(?<=[，,。！？!?;；：\s]))(?:就是说|然后的话|那个啥|怎么说呢|那个|这个)(?=[，,、\s])/g;

function normalizeSpacing(text: string): string {
  let out = text.trim();
  if (!out) return '';
  out = out
    .replace(/([，。！？；：、])\1+/g, '$1')
    .replace(/\s+([，。！？；：、）》”’])/g, '$1')
    .replace(/([，。！？；：、（《“‘])\s+/g, '$1')
    .replace(/^[，,、；;：:\s]+/, '')
    .replace(/[ \t]{2,}/g, ' ')
    .replace(/([\u4e00-\u9fa5])([A-Za-z0-9])/g, '$1 $2')
    .replace(/([A-Za-z0-9])([\u4e00-\u9fa5])/g, '$1 $2')
    .replace(/[，,]+([。！？!?；;])/g, '$1')
    .trim();
  return out;
}

export function applyHotwords(text: string, hotwords: HotwordItem[]): string {
  if (!text || hotwords.length === 0) return text;
  const rules: Array<[string, string]> = [];
  for (const h of hotwords) {
    const term = h.term.trim();
    if (!term) continue;
    for (const a of h.aliases) {
      if (a.trim() && a.trim() !== term) rules.push([a.trim(), term]);
    }
    if (/^[\x00-\x7F]+$/.test(term) && /[A-Za-z]/.test(term)) {
      rules.push([term.toLowerCase(), term]);
    }
  }
  rules.sort((a, b) => b[0].length - a[0].length);
  let out = text;
  for (const [alias, term] of rules) {
    const escaped = alias.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    const isAscii = /^[A-Za-z0-9_.\- ]+$/.test(alias);
    const re = isAscii
      ? new RegExp(`(?<![A-Za-z0-9_])${escaped}(?![A-Za-z0-9_])`, 'gi')
      : new RegExp(escaped, 'g');
    out = out.replace(re, term);
  }
  return out;
}

export function cleanTextLocally(
  raw: string,
  hotwords: HotwordItem[],
  applyRules = true,
): string {
  let out = raw.trim();
  if (!out) return '';
  if (applyRules) {
    out = out.replace(STANDALONE_FILLERS, '').replace(PHRASE_FILLERS, '');
    out = out.replace(/([\u4e00-\u9fa5])\1{2,}/g, '$1');
    out = out.replace(/((?:这个|那个|就是|然后|我们|你们|他们|可以|因为|所以|但是|我觉得))\1+/g, '$1');
    out = out.replace(/\b([A-Za-z]+)(?:\s+\1)+\b/gi, '$1');
    for (const re of SELF_CORRECTIONS) out = out.replace(re, '');
    out = normalizeSpacing(out);
  }
  if (hotwords.length > 0) {
    out = applyHotwords(out, hotwords);
    if (applyRules) out = normalizeSpacing(out);
  }
  return out.trim();
}
