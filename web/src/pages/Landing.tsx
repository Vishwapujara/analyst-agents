const POINTS = [
  ["Ask in plain English", "“Which products were returned most?” or “How did sales change month by month in 2011?” No SQL, no spreadsheets."],
  ["Numbers you can trust", "Every result is double-checked before you see it. If the data can't answer a question, you're told why."],
  ["See how it was worked out", "Each answer comes with a table, a chart where it helps, the method and the assumptions."],
];

const SAMPLE = [
  ["Gross sales", "£8,019,210.82"],
  ["Returns", "£428,750.21"],
  ["Net revenue", "£7,590,460.61"],
];

export default function Landing({ onSignIn }: { onSignIn: () => void }) {
  return (
    <div className="landing">
      <div className="landing-top">
        <section className="hero">
          <h1>Answers from your sales data, in plain English.</h1>
          <p className="lead">
            Ask about revenue, customers, products and returns, and get a clear answer in under a minute, with the
            table and chart to back it up.
          </p>
          <div className="hero-actions">
            <button className="btn large" onClick={onSignIn}>
              Sign in
            </button>
            <button className="link" onClick={onSignIn}>
              Create a free account
            </button>
          </div>
          <p className="fine">Free accounts can ask 3 new questions a day. Questions asked before are free.</p>
        </section>

        <figure className="sample" aria-label="An example answer">
          <div className="sample-head">
            <span>Example</span>
            <span className="num">answered in 21 seconds</span>
          </div>
          <div className="sample-body">
            <p className="sample-q">What was total revenue in the UK in 2011?</p>
            <p className="sample-a">
              Net revenue in the United Kingdom in 2011 was <strong>£7,590,460.61</strong>.
            </p>
            <table>
              <thead>
                <tr>
                  <th>Measure</th>
                  <th align="right">United Kingdom, 2011</th>
                </tr>
              </thead>
              <tbody>
                {SAMPLE.map(([k, v]) => (
                  <tr key={k}>
                    <td>{k}</td>
                    <td align="right">{v}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <ul className="sample-checks">
              <li><span className="check">✓</span> Net revenue = gross sales − returns</li>
              <li><span className="check">✓</span> Only UK orders from 2011 are counted</li>
            </ul>
          </div>
        </figure>
      </div>

      <ul className="how">
        {POINTS.map(([title, text]) => (
          <li key={title}>
            <strong>{title}</strong>
            <p>{text}</p>
          </li>
        ))}
      </ul>
    </div>
  );
}
