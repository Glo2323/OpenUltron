import { useEffect, useState, type ReactNode } from 'react';
import { X } from 'lucide-react';
import { errorText, saveQr } from '../lib/brain';
import { onNativePhone, onPhone } from '../lib/phone';
import { useDialogFocus } from '../lib/useDialogFocus';

// Tips: UPI in India, USDT (ERC-20) everywhere else. No link that opens a UPI app: PhonePe declines payments to a person that start from one.
const UPI = 'openultron@ybl';
const USDT = '0x0FCC9898c5b9a3AC2961a05bAcd983405F3Bc584';
export const WAYS = {
  upi: { treats: ['chai', 'coffee', 'dinner'], id: UPI, idName: 'UPI ID', other: 'Outside India? Tip with crypto', qr: '/support/upi.png', alt: 'UPI QR code' },
  usdt: { treats: ['coffee', 'tea', 'dinner'], id: USDT, idName: 'address', other: 'In India? Tip with UPI', qr: '/support/usdt-erc20.png', alt: 'QR code for the USDT (ERC-20) address' },
};
const inIndia = () => /^Asia\/(Kolkata|Calcutta)$/.test(Intl.DateTimeFormat().resolvedOptions().timeZone);

const STEAM = <path className="jv-steam" d="M38 26q-6-7 0-13t0-11M50 26q-6-7 0-13t0-11M62 26q-6-7 0-13t0-11" />;
const GLASS = (
  <>
    {STEAM}
    <path d="M30 34h40l-6 54H36z" fill="#ffffff26" stroke="#ffe9dc" strokeWidth="3" strokeLinejoin="round" />
    <path d="M33 44h34l-4.6 41H37.6z" fill="#c9793a" />
    <path d="M33 44h34l-.8 7H33.8z" fill="#eab27c" />
  </>
);
const PICTURES: Record<string, ReactNode> = {
  chai: GLASS,
  tea: GLASS,
  coffee: (
    <>
      {STEAM}
      <path d="M70 46h7a11 11 0 0 1 0 22h-8" fill="none" stroke="#fff3ea" strokeWidth="6" />
      <path d="M22 36h50v30a16 16 0 0 1-16 16H38a16 16 0 0 1-16-16z" fill="#fff3ea" />
      <ellipse cx="47" cy="37" rx="25" ry="6" fill="#5b2f1a" />
      <path d="M47 70l-9-9a5.5 5.5 0 0 1 9-6 5.5 5.5 0 0 1 9 6z" fill="#e23b2e" />
      <path d="M14 89h66" stroke="#fff3ea" strokeWidth="5" strokeLinecap="round" />
    </>
  ),
  dinner: (
    <>
      {STEAM}
      <ellipse cx="50" cy="66" rx="42" ry="20" fill="#d9c7bb" />
      <ellipse cx="50" cy="62" rx="42" ry="20" fill="#fff3ea" />
      <path d="M22 60a18 16 0 0 1 34 0q-17 9-34 0z" fill="#ffd97a" />
      <ellipse cx="66" cy="58" rx="13" ry="8" fill="#b4431f" />
      <ellipse cx="66" cy="56" rx="10" ry="5" fill="#f08a3c" />
      <path d="M36 71q12 6 26 0" stroke="#5fae57" strokeWidth="6" strokeLinecap="round" fill="none" />
    </>
  ),
};

/** A short ask for a tip: a treat that keeps changing, never an amount, and the QR code. */
export function SupportBill({ title, onClose, foot, children }: { title?: string; onClose: () => void; foot?: ReactNode; children: ReactNode }) {
  const [by, setBy] = useState<keyof typeof WAYS>(() => (inIndia() ? 'upi' : 'usdt'));
  const [said, setSaid] = useState('');
  const way = WAYS[by];
  const [turn, setTurn] = useState(0);
  const dialog = useDialogFocus<HTMLElement>(true);
  useEffect(() => {
    if (window.matchMedia?.('(prefers-reduced-motion:reduce)').matches) return;
    const id = window.setInterval(() => setTurn((t) => t + 1), 1800);
    return () => clearInterval(id);
  }, []);
  const treat = way.treats[turn % way.treats.length];
  return (
    <div className="jv-scrim jv-tour-scrim" onClick={onClose}>
      <section ref={dialog} tabIndex={-1} className={`jv-panel jv-bill ${foot ? 'jv-bill-footed' : ''}`} role="dialog" aria-modal="true" aria-label="Support Ultron" onClick={(e) => e.stopPropagation()}>
        <button className="jv-icon jv-bill-x" onClick={onClose} aria-label="Close" autoFocus>
          <X size={18} />
        </button>
        <div className="jv-bill-ask">
          {title && <h2>{title}</h2>}
          <div className="jv-treat">
            <svg key={treat} viewBox="0 0 100 96" aria-hidden="true">
              {PICTURES[treat]}
            </svg>
            <h2 aria-label={`Buy me a ${way.treats[0]}`}>
              Buy me a <b key={treat}>{treat}</b>
            </h2>
          </div>
          <p>Ultron is free, and one person builds it. If it made your day easier, treat me to one.</p>
          <div className="jv-pay">
            <img src={way.qr} alt={way.alt} />
            <div>
              <b>{by === 'upi' ? way.id : 'USDT (ERC-20)'}</b>
              <p role="status">
                {said ||
                  (by === 'usdt'
                    ? 'Send USDT on the Ethereum (ERC-20) network.'
                    : onPhone()
                      ? 'Save the QR code, then pick it from the gallery in your UPI app.'
                      : 'Scan with any UPI app.')}
              </p>
              {by === 'upi' && onNativePhone() && (
                <button className="jv-reset jv-go" onClick={() => void saveQr().then(() => setSaid('Saved to your gallery. Pick it in your UPI app.')).catch((e) => setSaid(errorText(e)))}>
                  Download QR
                </button>
              )}
              <button className="jv-reset" onClick={() => void navigator.clipboard.writeText(way.id).then(() => setSaid(`Copied: ${way.id}`)).catch(() => setSaid(way.id))}>
                Copy {way.idName}
              </button>
              <button className="jv-later" onClick={() => (setBy(by === 'upi' ? 'usdt' : 'upi'), setSaid(''))}>
                {way.other}
              </button>
            </div>
          </div>
          <div className="jv-bill-free">
            {children}
            <button className="jv-reset" onClick={onClose}>
              Not this time
            </button>
          </div>
        </div>
        {foot && <div className="jv-bill-foot">{foot}</div>}
      </section>
    </div>
  );
}
