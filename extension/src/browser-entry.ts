// Entry point for the bundle the crawler injects into pages (extension/dist/extractor.js).
// It exposes the extractor as window.__RedHerring.extractSegments.
import { extractSegments } from "./lib/extract";

(window as unknown as { __RedHerring: unknown }).__RedHerring = { extractSegments };
