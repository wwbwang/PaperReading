import React from "react";

function safeHref(href) {
  if (typeof href !== "string" || /[\\\u0000-\u001f\u007f]/.test(href)) return "";
  if (/^\/(?!\/)/.test(href)) return href;
  if (!/^https?:\/\//i.test(href)) return "";
  try {
    const url = new URL(href);
    return url.hostname && !url.username && !url.password ? href : "";
  } catch {
    return "";
  }
}

export const doiHref = doi => typeof doi === "string" && /^10\.\d{4,9}\/\S+$/i.test(doi)
  ? `https://doi.org/${doi.split("/").map(encodeURIComponent).join("/")}` : "";
export const orcidHref = orcid => typeof orcid === "string" && /^\d{4}-\d{4}-\d{4}-\d{3}[\dX]$/.test(orcid)
  ? `https://orcid.org/${orcid}` : "";

export function PaperLink({ href, children, ...props }) {
  const url = safeHref(href);
  if (!url) return null;
  return <a {...props} href={url}
    target={url.startsWith("/") ? undefined : "_blank"} rel={url.startsWith("/") ? undefined : "noopener noreferrer"}>{children}</a>;
}
