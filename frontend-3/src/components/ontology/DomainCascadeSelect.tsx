/** A cascading picker for the domain tree: industry, then domain, then subdomain. */
import { breadcrumb, type DomainTreeIndex } from "./domainTree";

const SELECT = "h-8 rounded-md border border-input bg-background px-2 text-sm disabled:opacity-50";
const LEVELS = ["Industry", "Domain", "Subdomain"];

export function DomainCascadeSelect({
  tree,
  value,
  onChange,
  className,
}: {
  tree: DomainTreeIndex;
  value: string | null;
  onChange: (id: string | null) => void;
  className?: string | undefined;
}) {
  const path = value ? breadcrumb(tree, value).map((c) => c.id) : [];
  const levels = LEVELS.map((label, i) => {
    const parent = i === 0 ? null : (path[i - 1] ?? undefined);
    const options = parent === undefined ? [] : (tree.children.get(parent) ?? []);
    return { label, options, current: path[i] ?? "", parent };
  });
  return (
    <div className={className ?? "flex flex-wrap gap-2"}>
      {levels.map((l, i) => (
        <select
          key={l.label}
          aria-label={l.label}
          className={SELECT}
          disabled={!l.options.length}
          value={l.current}
          onChange={(e) => onChange(e.target.value || (i === 0 ? null : (path[i - 1] ?? null)))}
        >
          <option value="">{i === 0 ? "Any industry" : `Any ${l.label.toLowerCase()}`}</option>
          {l.options.map((c) => (
            <option key={c.id} value={c.id}>
              {c.label}
            </option>
          ))}
        </select>
      ))}
    </div>
  );
}
