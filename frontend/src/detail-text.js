// 議員詳細ページ用に、経歴と質疑の文章を読みやすい単位へ分ける。文言は元の文章のまま使う。

const SPEAKER = /^\s*[○〇◯][^\s]{1,40}\s+/;
const CHAIR_OPENING = /会議を開きます|会議を開き、|を開会いたします|を開会します|委員会を再開/;
const GREETING =
  /おはよう|こんにちは|こんばんは|お疲れさま|よろしく|ありがとうござい|感謝(?:を)?(?:申し上げ|いたし|し)|質問の機会|質疑の機会|質問の時間|(?:党|会|クラブ|連合|維新|みらい|無所属|改革|公明|れいわ)[^。]{0,24}(?:です|でございます|と申します|であります)$/;
const ASKING = /伺|尋ね|聞き|聞か|お聞|質問|質疑|見解|意見|取り上げ|議論|お話|申し上げ|討論|答弁|確認/;
const LEAD_WORDS =
  /^(?:.*(?:まず初めに|まず最初に|まず最初は|最初に|まず|次に|続いて|続きまして|最後に|特に|とりわけ|引き続き|改めて|更に|関連して|例えば|今まさに)|また|そして|さらに|それから|それでは|では|じゃ|さて|一方|今日は|今回は|本日は|今回の|今般の|先般の|先ほどの|私からは|私の方から|私は|私も|この|その|こうした|そうした|ちょっと|もう一点|\d+点目は?|[一二三四五六七八九十]+点目は?|[一二三四五六七八九十]+つ目は?)+/;
const VAGUE =
  /^(?:何|今|次|以上|以下|私|皆|点|件|問題|質問|答弁|内容|状況|部分|法案|本案|本法|同|当該|前|上|中|下|者|方|事|順次|等々|様々|幾つか|数点|一点|二点|三点|[一二三四五六七八九十]+[点問つ]|各?大臣|総理|委員長|政府)(?:$|等|の(?:点|件|方|こと))|^(?:.{0,8}の)?(?:方向性|可能性|仕組み|見直し|改正案|修正案|法律案|主要テーマ|見解|対象|数字|課題|展望|課題と展望|デメリット|メリット|向上|促進|設置|例外的に.+|大きく.+|前回の.+|主な内容)$/;
const PROCEDURE =
  /異動|補欠|選任|辞任|参考人|国政調査|会議録|配付|資料|議事|動議|お諮り|手続|委員派遣|公聴会|申出|請願|事実関係|経緯|趣旨|提案理由|概要|調査の経過|審査の経過|結果|発言|御指摘|御答弁|お答え|日程|取扱い$/;
const SENTENCE_LIKE =
  /という|といった|とか|これ|それ|あれ|どう|どの|いかが|いか[がに]|ござ|ます|です|でし|まし|ました|した$|して$|ない$|って|わけ|ところ|こと$|こと等$|もの$|よう$|とき$|ため$|[はがをにへで]$|は[^ぁ-ん]|昔から|同じように|思[うい]|私/;

function stripSpeakers(speech) {
  return String(speech || "")
    .split(/\n{2,}/)
    .map((part) => part.replace(SPEAKER, "").trim())
    .filter(Boolean);
}

function sentences(text) {
  return text
    .replace(/〔[^〕]*〕|（(?:拍手|発言する者[^）]*)）/g, "")
    .replace(/[―─◇]+/g, " ")
    .split(/。|\n/)
    .map((sentence) => sentence.replace(/\s+/g, " ").trim())
    .filter(Boolean);
}

function topicIn(clause) {
  const text = clause.replace(/（[^）]*）/g, "").trim().replace(LEAD_WORDS, "").trim();
  if (text.length < 3 || text.length > 32) return "";
  if (!/^(?:[^ぁ-ん]|お[一-龠]|こども|ひとり|いじめ|ふるさと|がん|ごみ|たばこ)/.test(text)) return "";
  if (VAGUE.test(text) || PROCEDURE.test(text) || SENTENCE_LIKE.test(text)) return "";
  return text;
}

const BILL = /[一-龠々ァ-ヶー・]{2,24}(?:法|法律)等?の一部を改正する(?:等の)?法律案|[一-龠々ァ-ヶー]{0,8}年度(?:一般会計)?(?:補正)?予算案?/;
const GENERIC_WORDS =
  /具体的|検討|状況|背景|理由|要因|制度|設定|対策|対応|取組|方針|方策|方向性|影響|認識|見解|必要性|重要性|実効性|効果|課題|問題|見通し|将来|今後|現在|現状|現時点|実態|把握|政府|大臣|関係|利用|件数|内容|目的|意義|評価|改正|見直し|向上|促進|推進|強化|支援|事業|全般|関連|対象|根拠|基準|範囲|期間|目途|部分|体制|整備|運用|在り方|考え方|考え|進め方|実施|実現|実績|可能|推移|数字|基本的|総括|質/g;

// 話題の中心になる語。どの話題にも付く語を除いた、最も長い漢字・カタカナ・英字の並び。
function keyTerm(topic) {
  const runs = topic.replace(GENERIC_WORDS, " ").match(/[一-龠々ァ-ヶーＡ-Ｚａ-ｚA-Za-z]{2,}/g) || [];
  return runs.sort((x, y) => y.length - x.length)[0] || "";
}

function countOf(text, term) {
  return text.split(term).length - 1;
}

// 発言から「○○について（伺う・質問する）」の○○を、原文のまま取り出す。
// 一度触れただけの語を話題として見せないよう、繰り返し出てくるものに限る。
export function speechTopics(speech, max = 3) {
  const parts = stripSpeakers(speech);
  if (isChairing(parts)) return [];
  const all = parts.flatMap(sentences);
  const full = all.join("。");
  const found = [];
  const bill = full.slice(0, 400).match(BILL);
  // 「…に関する臨時措置法の…」のように、名前の途中からしか取れないものは使わない。
  if (bill && !/^(?:臨時|特別)?措置法|^(?:等に関する)?法律/.test(bill[0])) found.push({ topic: bill[0], order: -1, score: 100 });
  all.forEach((sentence, order) => {
    for (const match of sentence.matchAll(/([^、「」『』？！\s]{3,60}?)(?:について|に関して|に関し(?=、))/g)) {
      const before = sentence[match.index - 1];
      if (before && !/[、\s]/.test(before)) continue;
      const after = sentence.slice(match.index + match[0].length);
      if (!ASKING.test(after)) continue;
      const topic = topicIn(match[1]);
      const term = topic && keyTerm(topic);
      if (!term) continue;
      const count = countOf(full, term);
      const early = order < Math.max(6, all.length * 0.3);
      const asked = /伺|尋ね|聞き|質問/.test(after);
      // 冒頭で「○○について伺う」と述べた話題は2回、それ以外は3回以上出てくるものに限る。
      if (count < (early && asked ? 2 : 3)) continue;
      const score = Math.min(count, 12) + (early ? 3 : 0) + (asked ? 3 : 0);
      found.push({ topic, term, order, score });
    }
  });
  const chosen = [];
  for (const item of found.sort((x, y) => y.score - x.score || x.order - y.order)) {
    if (chosen.length >= max) break;
    if (chosen.some((known) => known.topic.includes(item.term) || (known.term && item.topic.includes(known.term)))) continue;
    chosen.push(item);
  }
  return chosen.sort((x, y) => x.order - y.order).map((item) => item.topic);
}

function isChairing(parts) {
  const opening = parts[0] || "";
  // 「次に、○○君。」のような指名だけで始まる発言も、会議の進行にあたる。
  return CHAIR_OPENING.test(opening.slice(0, 160)) || /^次に、[^。]{2,14}(?:君|さん)。$/.test(opening);
}

export function isChairSpeech(speech) {
  return isChairing(stripSpeakers(speech));
}

// 一覧に出す抜粋。冒頭の発言者名と挨拶だけを省く。全文表示には使わない。
export function speechExcerpt(speech, length = 110) {
  const all = stripSpeakers(speech).flatMap(sentences);
  let start = 0;
  while (start < Math.min(all.length - 1, 6) && GREETING.test(all[start]) && all[start].length < 90) start += 1;
  const text = all.slice(start).map((sentence) => (/[？！]$/.test(sentence) ? sentence : `${sentence}。`)).join("");
  return text.length <= length ? text : `${text.slice(0, length)}…`;
}

const COMMITTEE = /^[^\s。、]+?(?:委員会|審査会|調査会)(?:（[^）]{1,4}）)?$/;
const CAREER_PREFIX = /^(?:党|衆|参|衆議院|参議院|元|現|前|\S*\d年(?:\d+月)?)$/;

// 党サイト由来の経歴は、同じ内容が「区切りなし」「区切りあり」の順で2回入っている。
// 前半で空白が消えている位置が項目の切れ目なので、後半だけを項目に分けて返す。
function splitRepeated(text) {
  const compact = text.replace(/\s/g, "");
  const half = compact.length / 2;
  if (half < 4 || !Number.isInteger(half) || compact.slice(0, half) !== compact.slice(half)) return null;
  let seen = 0;
  let cut = 0;
  while (seen < half) {
    if (!/\s/.test(text[cut])) seen += 1;
    cut += 1;
  }
  const first = text.slice(0, cut).trim();
  const second = text.slice(cut).trim();
  const items = [""];
  let i = 0;
  for (const char of second) {
    if (!/\s/.test(char)) {
      items[items.length - 1] += char;
      while (/\s/.test(first[i] || "")) i += 1;
      i += 1;
    } else if (/\s/.test(first[i] || "")) {
      items[items.length - 1] += " ";
    } else {
      items.push("");
    }
  }
  return items.map((item) => item.trim()).filter(Boolean);
}

function splitWords(text) {
  const items = [];
  let prefix = "";
  for (const word of text.split(/\s+/).filter(Boolean)) {
    if (CAREER_PREFIX.test(word)) {
      prefix += `${word} `;
      continue;
    }
    items.push(prefix + word);
    prefix = "";
  }
  if (prefix) items.push(prefix.trim());
  return items;
}

// 「○○党 副代表 ○○党 税制調査会 会長」は、先頭の語が繰り返す位置で分ける。
function splitLabeled(text) {
  const words = text.split(/\s+/);
  if (words.filter((word) => word === words[0]).length < 2) return /。/.test(text) ? splitSentences(text) : splitWords(text);
  const items = [];
  for (const word of words) {
    if (word === words[0]) items.push(word);
    else items[items.length - 1] += ` ${word}`;
  }
  return items;
}

function splitSentences(text) {
  // 「二〇二四年」のような漢数字の〇では区切らない。
  return text
    .split(/(?<=。)(?![）」』])|(?<![一二三四五六七八九十〇])[〇○◯](?![一二三四五六七八九十〇])/)
    .map((item) => item.trim())
    .filter((item) => item && item !== "。");
}

const EVENT = /^((?:\d{4}|令和(?:\d+|元)|平成(?:\d+|元)|昭和\d+)年(?:\d+月)?)\s+(.+)$/;

// 「【学歴】」のような見出し行で分けた経歴。1行を1項目として扱う。
function splitHeaded(text) {
  if (!/^【[^】\n]+】[ \t]*$/m.test(text)) return null;
  const groups = [];
  for (const line of text.split(/\n/).map((part) => part.trim()).filter(Boolean)) {
    const heading = line.match(/^【([^】]+)】$/);
    if (heading) groups.push({ label: heading[1], items: [] });
    else if (groups.length) groups.at(-1).items.push(line);
    else groups.push({ label: "", items: [line] });
  }
  return groups.filter((group) => group.items.length);
}

const ERA_START = { 令和: 2018, 平成: 1988, 昭和: 1925 };

// 年表を古い順に並べるための数値。時期不明は最後に置き、同じ値どうしは元の順のままにする。
function eventOrder({ when }) {
  const match = when.match(/^(令和|平成|昭和)?(\d+|元)年(?:(\d+)月)?$/);
  if (!match) return Number.MAX_SAFE_INTEGER;
  const year = (ERA_START[match[1]] || 0) + (match[2] === "元" ? 1 : Number(match[2]));
  return year * 100 + Number(match[3] || 0);
}

// 経歴を [{ label, items, events }] に分ける。events は年表として見せる項目で、when が空なら時期不明。
export function careerGroups(value) {
  const text = String(value || "").trim();
  if (!text) return [];
  const headed = splitHeaded(text);
  return (headed || splitPlain(text)).map(({ label, items }) => {
    const matches = items.map((item) => item.match(EVENT));
    const isTimeline = headed ? /政治|活動/.test(label) : matches.filter(Boolean).length > items.length / 2;
    if (!isTimeline) return { label, items, events: [] };
    const events = items.flatMap((item, index) => {
      if (matches[index]) return [{ when: matches[index][1], text: matches[index][2] }];
      return headed ? [{ when: "", text: item.replace(/^時期未確認\s*/, "") }] : [];
    });
    return {
      label,
      // 見出しのない経歴では、年のない項目を時期不明と決めつけず、そのまま並べる。
      items: headed ? [] : items.filter((_, index) => !matches[index]),
      events: headed ? events.sort((x, y) => eventOrder(x) - eventOrder(y)) : events
    };
  });
}

// 見出し行のない、今の経歴。形式が分からない文章は1項目のまま返す。
function splitPlain(text) {
  const repeated = splitRepeated(text);
  if (repeated) return [{ label: "", items: repeated }];
  if (/^[^\s:：]{2,14}[:：]\s/.test(text) && /\s\/\s/.test(text)) {
    return text.split(/\s+\/\s+/).map((part) => {
      const match = part.match(/^([^:：]{2,14})[:：]\s*([\s\S]*)$/);
      return match ? { label: match[1], items: splitLabeled(match[2].trim()) } : { label: "", items: [part.trim()] };
    });
  }
  const groups = [];
  let rest = text;
  const asOf = rest.match(/^(\S{4,14}現在)\s+/);
  if (asOf) rest = rest.slice(asOf[0].length);
  const words = rest.split(/\s+/);
  const committees = [];
  while (words.length && COMMITTEE.test(words[0])) committees.push(words.shift());
  if (committees.length) {
    rest = rest.slice(rest.indexOf(committees.at(-1)) + committees.at(-1).length).trim();
    groups.push({
      label: asOf ? `所属委員会（${asOf[1]}）` : "所属委員会",
      items: committees.map((name) => name.replace("委員会（長）", "委員会（委員長）").replace("（理）", "（理事）").replace("（幹）", "（幹事）").replace("（長）", "（会長）"))
    });
  } else {
    rest = text;
  }
  if (rest) groups.push({ label: committees.length ? "経歴" : "", items: /[。〇○◯]/.test(rest) ? splitSentences(rest) : splitWords(rest) });
  return groups;
}
