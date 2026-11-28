// Shape of data/overview/tissue-layout.json.

export interface TissueZone {
  id: string;
  label: string;
  /** Exact `location` strings from the healthy-lung cards that place a card in this zone. */
  match: string[];
}

export interface TissueLayout {
  description?: string;
  zones: TissueZone[];
}
