/** Shared library and notebook shapes returned by the backend API. */

export type LayerType = "alpha" | "beta";

export type SavedStrategy = {
  id: string;
  name: string;
  code: string;
  symbols: string[] | null;
  universe_index: string | null;
  layer_type?: LayerType | string;
};

export type SavedPortfolioSleeve = {
  name: string;
  code: string;
  symbols: string[] | null;
  universe_index: string | null;
  weight: number;
  layer_type?: LayerType | string;
};

export type SavedPortfolio = {
  id: string;
  name: string;
  benchmark_symbol: string;
  compare_benchmark_symbols?: string[];
  sleeves: SavedPortfolioSleeve[];
};

export type NotebookSummary = {
  id: string;
  title: string;
  updated_at?: string;
  cell_count: number;
};
