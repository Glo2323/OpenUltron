import { renderToStaticMarkup } from 'react-dom/server';
import { afterEach, expect, it, vi } from 'vitest';
import { SupportBill, WAYS } from './SupportBill';

afterEach(() => vi.restoreAllMocks());

const smallest = (timeZone: string) => {
  vi.spyOn(Intl.DateTimeFormat.prototype, 'resolvedOptions').mockReturnValue({ timeZone } as Intl.ResolvedDateTimeFormatOptions);
  const html = renderToStaticMarkup(<SupportBill bill={{ rows: [], total: 0 }} onClose={() => undefined}>{null}</SupportBill>);
  return /<small>([^<]*)<\/small>/.exec(html)?.[1];
};

it('calls the smallest tip a coffee abroad and a chai in India', () => {
  expect(smallest('America/New_York')).toBe('a coffee');
  expect(smallest('Asia/Kolkata')).toBe('a chai');
});

it('never shows a chai next to crypto, and shows both in India', () => {
  expect(WAYS.usdt.cups.join(' ')).not.toMatch(/chai|चाय/);
  expect(WAYS.upi.cups).toEqual(expect.arrayContaining(['a chai', 'a coffee', 'चाय']));
});
