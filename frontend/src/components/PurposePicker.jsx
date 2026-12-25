import { useRef } from 'react';
import { Check } from 'lucide-react';
import { MATCH_PURPOSES } from '../lib/client';

const PurposePicker = ({ value, onChange }) => {
  const optionRefs = useRef([]);

  const handleKeyDown = (event, index) => {
    const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[event.key];
    if (!step) {
      return;
    }
    event.preventDefault();
    const nextIndex = (index + step + MATCH_PURPOSES.length) % MATCH_PURPOSES.length;
    onChange(MATCH_PURPOSES[nextIndex].id);
    optionRefs.current[nextIndex]?.focus();
  };

  return (
    <div
      role="radiogroup"
      aria-labelledby="purpose-heading"
      className="grid grid-cols-2 gap-3 lg:grid-cols-4 lg:gap-4"
    >
      {MATCH_PURPOSES.map((option, index) => {
        const selected = option.id === value;
        return (
          <button
            key={option.id}
            ref={(element) => { optionRefs.current[index] = element; }}
            type="button"
            role="radio"
            aria-checked={selected}
            tabIndex={selected ? 0 : -1}
            data-testid={`purpose-${option.id}`}
            onClick={() => onChange(option.id)}
            onKeyDown={(event) => handleKeyDown(event, index)}
            className={`relative flex min-h-[128px] w-full flex-col items-start gap-2 border-2 border-border p-4 text-left transition-all sm:p-5
              ${selected ? 'bg-primary shadow-brutal' : 'bg-surface hover:-translate-y-0.5 hover:shadow-brutal'}`}
          >
            {selected && (
              <span className="absolute right-3 top-3 flex h-6 w-6 items-center justify-center rounded-full border-2 border-border bg-surface">
                <Check className="h-3.5 w-3.5" strokeWidth={3} />
              </span>
            )}
            <option.icon className="h-7 w-7" strokeWidth={2.5} />
            <span className="pr-6 font-heading text-base font-bold leading-tight sm:text-lg">{option.label}</span>
            <span className={`text-xs leading-snug sm:text-sm ${selected ? 'text-text-primary' : 'text-text-secondary'}`}>
              {option.desc}
            </span>
          </button>
        );
      })}
    </div>
  );
};

export { PurposePicker };
