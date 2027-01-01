import { lazy, Suspense } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import type { Citation } from '@/lib/types';

const CodeHighlight = lazy(() => import('./CodeHighlight'));

export function MarkdownContent({
  content,
  citations = [],
  onCitationClick,
}: {
  content: string;
  citations?: Citation[];
  onCitationClick?: (index: number) => void;
}) {
  // Convert citation markers like [1] into links handled by our custom anchor renderer
  const citationIndices = new Set(citations.map((c) => c.index));
  // Preserve fenced and inline code blocks so array indexes like arr[1] are never altered.
  const processed = content
    .split(/(```[\s\S]*?```|`[^`\n]*`)/g)
    .map((part) =>
      part.startsWith('`')
        ? part
        : part.replace(/\s*(?:\[(\d{1,2})\]|【(\d{1,2})】)/g, (match, standard, alternate) => {
            const n = Number(standard ?? alternate);
            return citationIndices.has(n) ? ` [${n}](#cite-${n})` : match;
          }),
    )
    .join('');

  return (
    <div className="prose-chat max-w-reading">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          a({ href, children }) {
            if (href && href.startsWith('#cite-')) {
              const idx = Number(href.replace('#cite-', ''));
              return (
                <button
                  type="button"
                  onClick={(e) => {
                    e.preventDefault();
                    onCitationClick?.(idx);
                  }}
                  className="mx-0.5 inline-flex h-5 min-w-5 items-center justify-center rounded-sm bg-accent-soft px-1 align-super text-[11px] font-semibold text-accent hover:underline"
                  title="View source"
                >
                  {idx}
                </button>
              );
            }
            return (
              <a href={href} target="_blank" rel="noopener noreferrer">
                {children}
              </a>
            );
          },
          code({ className, children, ...props }: any) {
            const match = /language-(\w+)/.exec(className || '');
            const codeStr = String(children).replace(/\n$/, '');
            const isBlock = Boolean(match) || codeStr.includes('\n');
            if (isBlock) {
              return (
                <Suspense fallback={<pre><code>{codeStr}</code></pre>}>
                  <CodeHighlight code={codeStr} language={match?.[1] || 'text'} />
                </Suspense>
              );
            }
            return (
              <code className="bg-muted px-1 py-0.5 rounded-sm" {...props}>
                {children}
              </code>
            );
          },
        }}
      >
        {processed}
      </ReactMarkdown>
    </div>
  );
}
