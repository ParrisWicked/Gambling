import { Link } from "wouter";
export default function NotFound() {
  return (
    <div className="rise mx-auto max-w-md py-16 text-center">
      <div className="font-mono text-[10px] uppercase tracking-[0.25em] text-accent">404</div>
      <h1 className="mt-1 text-3xl font-extrabold">No such page</h1>
      <p className="mt-2 text-sm text-muted-foreground">This address is not part of the observation desk.</p>
      <Link href="/" data-testid="link-home" className="mt-4 inline-block rounded-md bg-primary px-4 py-2 text-sm font-semibold text-primary-foreground">Back to overview</Link>
    </div>
  );
}
