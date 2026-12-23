import React from 'react';

const DIGITS = ['0', '1', '2', '3', '4', '5', '6', '7', '8', '9'];

interface RollingNumberProps {
  value: string | number;
  className?: string;
  style?: React.CSSProperties;
}

export const RollingNumber: React.FC<RollingNumberProps> = ({ value, className, style }) => {
  const text = String(value);
  const chars = Array.from(text);
  const len = chars.length;
  return (
    <span
      className={`rolling-number${className ? ` ${className}` : ''}`}
      style={style}
      aria-label={text}
    >
      {chars.map((ch, i) => {
        const key = len - 1 - i;
        if (ch >= '0' && ch <= '9') {
          return (
            <span key={key} className="rolling-digit" aria-hidden="true">
              <span
                className="rolling-digit-col"
                style={{ '--rolling-digit': Number(ch) } as React.CSSProperties}
              >
                {DIGITS.map((d) => (
                  <span key={d} className="rolling-digit-cell">
                    {d}
                  </span>
                ))}
              </span>
            </span>
          );
        }
        return (
          <span key={key} className="rolling-char" aria-hidden="true">
            {ch === ' ' ? '\u00A0' : ch}
          </span>
        );
      })}
    </span>
  );
};
