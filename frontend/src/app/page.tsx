const layers = [
  {
    name: "Alpha",
    description: "Custom strategies: target weights computed against the shared strategy interface.",
  },
  {
    name: "Beta",
    description: "Broad market index exposure. Every alpha stream is measured against this.",
  },
];

const metrics = [
  { label: "Information Ratio", value: "—" },
  { label: "Tracking Error", value: "—" },
  { label: "Active Return", value: "—" },
  { label: "Hit Rate", value: "—" },
  { label: "Max Drawdown", value: "—" },
  { label: "Sharpe", value: "—" },
];

export default function Home() {
  return (
    <div className="min-h-screen bg-zinc-950 text-zinc-100 font-sans">
      <header className="border-b border-zinc-800 px-8 py-5">
        <div className="mx-auto flex max-w-6xl items-center justify-between">
          <span className="text-lg font-semibold tracking-tight">
            HEIMDALL
          </span>
          <span className="text-xs uppercase tracking-widest text-zinc-500">
            Portfolio Terminal
          </span>
        </div>
      </header>

      <main className="mx-auto max-w-6xl px-8 py-16">
        <h1 className="max-w-2xl text-4xl font-semibold leading-tight tracking-tight">
          Build strategies. Backtest fast. See everything.
        </h1>
        <p className="mt-4 max-w-xl text-zinc-400">
          An alpha layer on top of a beta layer, backtested on Norgate data with
          a blended engine, and measured ex ante and ex post.
        </p>

        <div className="mt-12 grid gap-4 sm:grid-cols-2">
          {layers.map((layer) => (
            <div
              key={layer.name}
              className="rounded-lg border border-zinc-800 bg-zinc-900/50 p-6"
            >
              <div className="text-xs uppercase tracking-widest text-zinc-500">
                {layer.name} layer
              </div>
              <p className="mt-2 text-sm text-zinc-300">{layer.description}</p>
            </div>
          ))}
        </div>

        <div className="mt-8 rounded-lg border border-zinc-800 bg-zinc-900/50 p-6">
          <div className="text-xs uppercase tracking-widest text-zinc-500">
            Ex post analytics
          </div>
          <div className="mt-4 grid grid-cols-2 gap-6 sm:grid-cols-3">
            {metrics.map((metric) => (
              <div key={metric.label}>
                <div className="text-2xl font-semibold tabular-nums">
                  {metric.value}
                </div>
                <div className="mt-1 text-xs text-zinc-500">{metric.label}</div>
              </div>
            ))}
          </div>
        </div>
      </main>
    </div>
  );
}
