import type { ReactNode } from "react";

interface Props {
  children: ReactNode;
  empty?: ReactNode;
  isEmpty?: boolean;
}

export function TableView({ children, empty, isEmpty }: Props) {
  return <div className="geist-table-view">{isEmpty ? empty : children}</div>;
}
