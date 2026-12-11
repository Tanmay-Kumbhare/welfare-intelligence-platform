import { useState } from "react";
import { Link } from "react-router-dom";
import Card from "../../components/ui/Card";
import Input from "../../components/ui/Input";
import Button from "../../components/ui/Button";
import { authService } from "../../services/api";
import { extractApiErrorMessage } from "../../utils/apiError";

export default function AdminAccessRequestPage() {
  const [fields, setFields] = useState({ full_name: "", email: "", password: "", reason: "" });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [submitted, setSubmitted] = useState(false);

  const submit = async (event) => {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      await authService.requestAdminAccess(fields);
      setSubmitted(true);
    } catch (requestError) {
      setError(extractApiErrorMessage(requestError, "Could not submit your request."));
    } finally {
      setBusy(false);
    }
  };

  return <div className="max-w-xl mx-auto">
    <div className="mb-7"><p className="text-xs uppercase tracking-widest text-accent-ink mb-2">VidyaSetu · Admin Console</p><h1 className="text-3xl mb-2">Request administrator access</h1><p>Admin access is granted only after review by an existing administrator. Your account will not have citizen access.</p></div>
    {submitted ? <Card><div role="status"><h2 className="text-xl mb-2">Request submitted</h2><p className="text-sm text-ink-soft">Your account is pending administrator review. Sign-in will be available after approval.</p><p className="text-sm mt-4"><Link to="/login?mode=admin" className="text-accent-ink underline">Return to admin sign-in</Link></p></div></Card> : <Card><form onSubmit={submit}>
      {error && <p role="alert" className="mb-4 rounded-md bg-excl-tint p-3 text-sm text-excl-ink">{error}</p>}
      <Input id="admin-request-name" label="Full name" autoComplete="name" required value={fields.full_name} onChange={(e) => setFields({ ...fields, full_name: e.target.value })} />
      <Input id="admin-request-email" label="Email" type="email" autoComplete="email" required value={fields.email} onChange={(e) => setFields({ ...fields, email: e.target.value })} />
      <Input id="admin-request-password" label="Password" type="password" autoComplete="new-password" minLength={8} required hint="Used to sign in after the request is approved." value={fields.password} onChange={(e) => setFields({ ...fields, password: e.target.value })} />
      <div className="mb-5"><label htmlFor="admin-request-reason" className="block text-[0.8125rem] font-medium mb-1.5">Why do you need administrator access? <span className="text-excl-ink">*</span></label><textarea id="admin-request-reason" required minLength={10} maxLength={1000} rows={4} className="w-full rounded-sm border border-line bg-white px-3 py-2 text-sm focus:outline-2 focus:outline-accent" value={fields.reason} onChange={(e) => setFields({ ...fields, reason: e.target.value })} /><p className="text-xs text-ink-soft mt-1">Explain your role in maintaining scheme information or reviewing access requests.</p></div>
      <div className="flex items-center justify-between gap-3 flex-wrap"><Button type="submit" disabled={busy}>{busy ? "Submitting…" : "Submit for review"}</Button><Link to="/login?mode=admin" className="text-sm text-ink-soft underline">Already approved? Sign in</Link></div>
    </form></Card>}
  </div>;
}
