// The pages (sections) of the dashboard, in the order of their tabs and number keys.

export const PAGES = ['OVERVIEW', 'TRAVERSAL', 'CAMERA', 'MAPPING', 'DIAGNOSTICS', 'CONTROLS', 'RADO', 'ABEX', 'ARM'] as const;
export type Page = (typeof PAGES)[number];

/** Pages renamed or taken away on 2026-12-10 (the lidar was taken off the rover, FUSION became MAPPING, RECON
 *  became RADO): an address or a stored choice of one of them opens the page that took its place. */
const FORMER: Record<string, Page> = { RECON: 'RADO', FUSION: 'MAPPING', LIDAR: 'MAPPING' };

/** The page of a name as it is written in an address (#mapping) or was stored, or undefined. */
export function pageNamed(name: string | null | undefined): Page | undefined {
  const upper = (name ?? '').replace('#', '').toUpperCase();
  return PAGES.find((page) => page === upper) ?? FORMER[upper];
}
