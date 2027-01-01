const STEPS = [
  ["Plan", "Rules and approved metric definitions turn your question into analysis steps."],
  ["Compute", "A model writes pandas code; it runs in an isolated sandbox with no internet."],
  ["Check", "Rule checks and a second model review the result before anyone sees it."],
  ["Report", "You get the answer, a table, a chart, the method and the code, every number verified."],
];

export default function Landing({ onSignIn }: { onSignIn: () => void }) {
  return (
    <div className="landing">
      <section className="hero">
        <p className="eyebrow">AI data analyst · Online Retail II</p>
        <h1>Ask a business question. Get a checked answer.</h1>
        <p className="lead">
          A team of agents plans the analysis, runs the code in a sandbox, reviews the result and writes a report,
          in about half a minute.
        </p>
        <div className="hero-example">
          <span className="muted">“What was total revenue in the UK in 2011?”</span>
          <strong>£7,590,460.61 net: £8,019,210.82 gross sales minus £428,750.21 returns.</strong>
        </div>
        <button className="btn large" onClick={onSignIn}>
          Sign in or create an account
        </button>
        <p className="muted small-text">
          Free to try: 3 new questions a day per person. It runs on a free model tier, so the whole site has a daily
          limit too. Repeated questions come from the cache and don't count.
        </p>
      </section>
      <ol className="how">
        {STEPS.map(([title, text], i) => (
          <li key={title}>
            <span className="how-n">{i + 1}</span>
            <div>
              <strong>{title}</strong>
              <p>{text}</p>
            </div>
          </li>
        ))}
      </ol>
    </div>
  );
}
