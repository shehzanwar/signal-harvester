import { useState } from "react";
import type { Article } from "../../types";
import { SectionHeading } from "./SectionHeading";

/** Private reader only: the extracted text of a free article. */
export function ReaderView({ text }: { text: string }) {
  const [open, setOpen] = useState(false);
  return (
    <section>
      <SectionHeading mb={2}>Reader view</SectionHeading>
      <button
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        className="text-xs px-3 py-1.5 rounded border border-neutral-700 text-neutral-300 hover:text-white"
      >
        {open ? "Hide article text" : "Read here"}
      </button>
      {open && (
        <div className="mt-3 space-y-3 text-sm text-neutral-200 leading-relaxed">
          {text
            .split(/\n+/)
            .filter(Boolean)
            .map((paragraph, i) => (
              <p key={i}>{paragraph}</p>
            ))}
        </div>
      )}
    </section>
  );
}

/** Private reader only: the library's access page for a paywalled outlet. */
export function LibraryLink({ library }: { library: NonNullable<Article["library"]> }) {
  return (
    <a
      href={library.url}
      target="_blank"
      rel="noopener noreferrer"
      title={library.name}
      className="block w-full text-center py-2 rounded-lg border border-blue-800 bg-blue-950
                 text-sm text-blue-200 hover:text-white transition-colors"
    >
      Open via library
    </a>
  );
}
