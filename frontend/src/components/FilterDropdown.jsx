import { useEffect, useRef, useState } from 'react';

// A labelled filter button that opens a panel underneath it.
// Closes on a click outside, on Escape, or when the panel calls close().
// `plain` draws a text-style button with no label above it (used for the search-profile menus).
export default function FilterDropdown({ label, summary, children, wide = false, plain = false, align = 'left' }) {
  const [open, setOpen] = useState(false);
  const ref = useRef(null);

  useEffect(() => {
    if (!open) return undefined;
    const onClick = (e) => { if (ref.current && !ref.current.contains(e.target)) setOpen(false); };
    const onKey = (e) => { if (e.key === 'Escape') setOpen(false); };
    document.addEventListener('mousedown', onClick);
    document.addEventListener('keydown', onKey);
    return () => { document.removeEventListener('mousedown', onClick); document.removeEventListener('keydown', onKey); };
  }, [open]);

  return (
    <div className={plain ? 'filter plain' : 'filter'} ref={ref}>
      {label && <span className="filter-label">{label}</span>}
      {/* Screen readers hear the label too ("Lease left: Any"), not only the current value. */}
      <button type="button" className={`filter-button${open ? ' open' : ''}${plain ? ' plain' : ''}`} aria-expanded={open}
              aria-label={label && typeof summary === 'string' ? `${label}: ${summary}` : undefined}
              onClick={() => setOpen((o) => !o)}>
        <span>{summary}</span>
        <svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true"><path d="M2 4l4 4 4-4" fill="none" stroke="currentColor" strokeWidth="1.6" /></svg>
      </button>
      {open && (
        <div className={`filter-panel${wide ? ' wide' : ''}${align === 'right' ? ' right' : ''}`}>
          {typeof children === 'function' ? children(() => setOpen(false)) : children}
        </div>
      )}
    </div>
  );
}
