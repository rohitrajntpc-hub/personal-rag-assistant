import * as React from 'react';
import { cn } from '@/lib/utils';
import { ChevronDown } from 'lucide-react';

export interface NativeSelectProps extends React.SelectHTMLAttributes<HTMLSelectElement> {}

export const Select = React.forwardRef<HTMLSelectElement, NativeSelectProps>(
  ({ className, children, ...props }, ref) => (
    <div className={cn('relative inline-flex items-center w-full', className)}>
      <select
        ref={ref}
        className="appearance-none w-full h-10 rounded-md bg-background border border-border pl-3 pr-8 text-sm text-foreground focus-visible:border-accent focus-visible:outline-none disabled:opacity-50"
        {...props}
      >
        {children}
      </select>
      <ChevronDown className="pointer-events-none absolute right-2.5 h-4 w-4 text-muted-foreground" />
    </div>
  ),
);
Select.displayName = 'Select';
