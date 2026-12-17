import type { ReactNode } from "react";
import "./library.css";

export default function LibraryLayout({children}: {children:ReactNode}) {
  return <div className="device-library">{children}</div>;
}
