import {japaneseTransforms} from '../../../yomitan-master/ext/js/language/ja/japanese-transforms.js';
import {englishTransforms} from '../../../yomitan-master/ext/js/language/en/english-transforms.js';
import {LanguageTransformer} from '../../../yomitan-master/ext/js/language/language-transformer.js';
import * as preprocessing from '../../../yomitan-master/ext/js/language/ja/japanese-text-preprocessors.js';
const jaTransformer = new LanguageTransformer();
jaTransformer.addDescriptor(japaneseTransforms);
const enTransformer = new LanguageTransformer();
enTransformer.addDescriptor(englishTransforms);

function collectDeinflections(transformer, text) {
  const out = [];
  for (const item of transformer.transform(text)) {
    const t = item && item.text;
    if (t && !out.includes(t)) out.push(t);
  }
  return out;
}

globalThis.YomitanJapanese = {
  deinflect(text) {
    return collectDeinflections(jaTransformer, text);
  },
  preprocess(text) {
    let variants = [text];
    for (const key of Object.keys(preprocessing)) {
      const processor = preprocessing[key];
      if (!processor || typeof processor.process !== 'function') continue;
      const next = [];
      for (const value of variants) {
        let processed;
        try {
          processed = processor.process(value) || [];
        } catch (e) {
          processed = [];
        }
        for (const item of processed) {
          if (typeof item === 'string' && item && !next.includes(item)) {
            next.push(item);
          }
        }
      }
      if (next.length) variants = next.slice(0, 8);
    }
    return variants;
  }
};

globalThis.YomitanEnglish = {
  deinflect(text) {
    return collectDeinflections(enTransformer, text);
  }
};
