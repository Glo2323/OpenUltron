/**
 * The morning brief on the phone, without the PC and without an AI: the day, the weather, three
 * headlines, and the battery when it is low. Each part that can't be had is left out and named.
 */
import { invoke } from '@tauri-apps/api/core';
import { forecast, lookup, readNews, SKY } from './skills';

const LOW = 30; // percent of battery worth mentioning before you leave
const WET = 50; // percent chance of rain worth an umbrella

async function sky(city: string, signal: AbortSignal): Promise<string> {
  const found = await forecast(city, signal);
  if (found === '') return 'For the weather, say “morning brief for” and your city once.';
  if (!found) return `I found no place called ${city || 'that'}.`;
  const { at, c, d } = found, n = Math.round, rain = d.precipitation_probability_max[0];
  return (
    `In ${at.name} it’s ${n(c.temperature_2m)} degrees and ${SKY[c.weather_code] ?? 'mixed'}. ` +
    `Today: ${SKY[d.weather_code[0]] ?? 'mixed'}, ${n(d.temperature_2m_min[0])} to ${n(d.temperature_2m_max[0])} degrees` +
    (rain >= WET ? `, ${rain} percent chance of rain, so take an umbrella.` : '.')
  );
}

async function headlines(): Promise<string> {
  // "Title - Paper (28 Dec 2026)": only the title is worth hearing.
  const titles = readNews(await lookup('news', '')).slice(0, 3).map((x) => x.replace(/ \(\d+ \w+ \d+\)$/, '').replace(/ - (?!.* - ).*$/, '').trim());
  if (!titles.length) throw new Error('no news');
  return `In the news: ${titles.map((x) => (/[.!?]$/.test(x) ? x : `${x}.`)).join(' ')}`;
}

async function battery(): Promise<string> {
  const said = (await invoke<{ said?: string }>('plugin:ultroncommand|run', { action: 'battery' })).said ?? '';
  return Number(said.match(/(\d+) percent/)?.[1] ?? 100) < LOW && !/charging/.test(said) ? said : '';
}

/** What Ultron says. *city* is remembered for the next time; empty means the last one. Never throws. */
export async function brief(city: string): Promise<string> {
  const now = new Date(), h = now.getHours(), soon = AbortSignal.timeout(12_000);
  const late = new Promise<never>((_, no) => soon.addEventListener('abort', () => no(new Error('too slow'))));
  const got = async (part: Promise<string>) => Promise.race([part, late]).catch(() => null);
  const [weather, news, power] = await Promise.all([got(sky(city, soon)), got(headlines()), got(battery())]);
  const missing = [weather === null && 'the weather', news === null && 'the news'].filter(Boolean);
  return [
    `Good ${h >= 4 && h < 12 ? 'morning' : h >= 12 && h < 17 ? 'afternoon' : 'evening'}.`,
    `It’s ${now.toLocaleDateString('en-GB', { weekday: 'long', day: 'numeric', month: 'long' }).replace(/^(\w+) /, '$1, ')}.`,
    weather,
    news,
    power,
    missing.length === 2 ? 'I couldn’t reach the internet for the weather and the news.' : missing.length ? `I couldn’t get ${missing[0]}.` : '',
  ].filter(Boolean).join(' ');
}
