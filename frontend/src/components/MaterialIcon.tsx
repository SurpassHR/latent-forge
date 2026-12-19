import React from 'react';

interface MaterialIconProps {
  name: string;
  size?: number;
  filled?: boolean;
  className?: string;
  style?: React.CSSProperties;
}

export const MaterialIcon: React.FC<MaterialIconProps> = ({
  name,
  size = 20,
  filled = false,
  className = '',
  style,
}) => {
  return (
    <span
      className={`mat-symbol ${filled ? 'filled' : ''} ${className}`}
      style={{ fontSize: `${size}px`, ...style }}
      aria-hidden="true"
    >
      {name}
    </span>
  );
};
