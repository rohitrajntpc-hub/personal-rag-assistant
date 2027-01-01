import { PrismAsyncLight } from 'react-syntax-highlighter';
import { oneDark, oneLight } from 'react-syntax-highlighter/dist/esm/styles/prism';
import { useUIStore } from '@/stores/uiStore';

export default function CodeHighlight({ code, language }: { code: string; language: string }) {
  const theme = useUIStore((state) => state.theme);

  return (
    <PrismAsyncLight
      style={theme === 'dark' ? oneDark : oneLight}
      language={language}
      PreTag="div"
      customStyle={{ borderRadius: '4px', fontSize: '0.85rem' }}
    >
      {code}
    </PrismAsyncLight>
  );
}
