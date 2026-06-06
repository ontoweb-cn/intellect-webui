// ── Quartz Configuration Template ─────────────────────────────────────────
// Used by quartz/build.sh to generate static vault sites.
// Site title and base path are injected via environment variables:
//   QUARTZ_SITE_TITLE  — page title and site name
//   QUARTZ_BASE_PATH   — URL base path (e.g. "/vault" or "/vault/p/my-project")
// ──────────────────────────────────────────────────────────────────────────

import { QuartzConfig } from "./quartz/cfg"

const title = process.env.QUARTZ_SITE_TITLE || "LLM Wiki"
const basePath = process.env.QUARTZ_BASE_PATH || "/vault"

const config: QuartzConfig = {
  configuration: {
    pageTitle: title,
    title: title,
    enableSPA: true,
    enablePopovers: true,
    analytics: null,
    locale: "zh-CN",
    baseUrl: basePath,
    ignorePatterns: [
      "raw/**",
      "log*.md",
      "SCHEMA.md",
      "templates/**",
      ".obsidian/**",
      ".trash/**",
      ".git/**",
      "node_modules/**",
    ],
    defaultDateType: "modified",
    generateSocialImages: false,
    theme: {
      cdnCaching: true,
      typography: {
        header: "Schibsted Grotesk",
        body: "Source Sans Pro",
        code: "IBM Plex Mono",
      },
      colors: {
        lightMode: {
          light: "#faf8f8",
          lightgray: "#f0efef",
          gray: "#b8b8b8",
          darkgray: "#4e4e4e",
          dark: "#2b2b2b",
          secondary: "#284b63",
          tertiary: "#84a59d",
          highlight: "rgba(143, 159, 169, 0.15)",
          textHighlight: "#fff23688",
        },
        darkMode: {
          light: "#1a1a2e",
          lightgray: "#252537",
          gray: "#646464",
          darkgray: "#d4d4d4",
          dark: "#ebebec",
          secondary: "#7b97aa",
          tertiary: "#84a59d",
          highlight: "rgba(143, 159, 169, 0.15)",
          textHighlight: "#b3aa0288",
        },
      },
    },
  },
  plugins: {
    transformers: [
      "FrontMatter",
      "CreatedModifiedDate",
      "SyntaxHighlighting",
      "ObsidianFlavoredMarkdown",
      "GitHubFlavoredMarkdown",
      "TableOfContents",
      "CrawlLinks",
      "Latex",
      "Description",
    ],
    filters: ["RemoveDrafts"],
    emitters: [
      "AliasRedirects",
      "ComponentResources",
      "ContentPage",
      "FolderPage",
      "TagPage",
      "ContentIndex",
      "Assets",
      "Static",
      "CNAME",
    ],
  },
}

export default config
