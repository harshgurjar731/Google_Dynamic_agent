/**
 * Renders chat and answer markdown with GFM and syntax-highlighted code. There are no outer
 * margins, because the bubble already pads its content; wide tables scroll inside the bubble.
 */
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { Prism as SyntaxHighlighter } from "react-syntax-highlighter";
import { oneDark } from "react-syntax-highlighter/dist/esm/styles/prism";

import { cn } from "@/lib/utils";

export function Markdown({
  children,
  className,
}: {
  children: string;
  className?: string | undefined;
}) {
  return (
    <div className={cn("markdown-body [&>*:first-child]:mt-0 [&>*:last-child]:mb-0", className)}>
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          code({ className: cls, children: code, ...rest }) {
            const lang = /language-(\w+)/.exec(cls ?? "")?.[1];
            const text = String(code ?? "").replace(/\n$/, "");
            if (!lang && !text.includes("\n"))
              return (
                <code className={cls} {...rest}>
                  {code}
                </code>
              );
            return (
              <SyntaxHighlighter
                language={lang ?? "text"}
                style={oneDark}
                PreTag="div"
                customStyle={{ margin: 0, borderRadius: 8, fontSize: 12 }}
              >
                {text}
              </SyntaxHighlighter>
            );
          },
          table({ children: rows }) {
            return (
              <div className="custom-scrollbar max-w-full overflow-x-auto">
                <table>{rows}</table>
              </div>
            );
          },
          a({ children: text, href }) {
            return (
              <a href={href} target="_blank" rel="noreferrer">
                {text}
              </a>
            );
          },
        }}
      >
        {children}
      </ReactMarkdown>
    </div>
  );
}
