import { ChevronRight } from "lucide-react";
import { Link } from "react-router-dom";

/** Shared, compact heading hierarchy for administration pages. */
export default function AdminPageHeader({ title, description, section = "Administration", actions, breadcrumbs = [] }) {
  return <div className="mb-6 flex flex-wrap items-end justify-between gap-4 border-b border-[#e5e0d5] pb-5">
    <div className="min-w-0">
      <div className="mb-2 flex flex-wrap items-center gap-1.5 text-[11px] font-medium uppercase tracking-[0.12em] text-slate-500">
        <span>{section}</span>{breadcrumbs.map((crumb, index) => <span className="inline-flex items-center gap-1.5" key={`${crumb.label}-${index}`}><ChevronRight className="h-3 w-3"/>{crumb.to ? <Link className="hover:text-[#102947]" to={crumb.to}>{crumb.label}</Link> : <span>{crumb.label}</span>}</span>)}
      </div>
      <h1 className="text-2xl font-semibold tracking-tight text-[#102947] sm:text-[28px]">{title}</h1>
      {description && <p className="mt-1.5 max-w-3xl text-sm leading-6 text-slate-600">{description}</p>}
    </div>
    {actions && <div className="flex shrink-0 flex-wrap items-center gap-2">{actions}</div>}
  </div>;
}
