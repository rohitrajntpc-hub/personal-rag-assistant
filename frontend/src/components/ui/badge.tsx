import * as React from 'react';
import { cn } from '@/lib/utils';

export function Badge({
  className,
  variant = 'default',
  ...props
}: React.HTMLAttributes<HTMLSpanElement> & { variant?: 'default' | 'accent' | 'danger' }) {
  return (
    <span
      className={cn(
        'inline-flex items-center rounded-md px-2 py-0.5 text-xs font-semibold',
        variant === 'default' && 'bg-muted text-muted-foreground',
        variant === 'accent' && 'bg-accent-soft text-accent',
        variant === 'danger' && 'bg-red-500/10 text-danger',
        className,
      )}
      {...props}
    />
  );
}
