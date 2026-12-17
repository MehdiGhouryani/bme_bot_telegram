import {connection} from "next/server";
import type {ReactNode} from "react";

export default async function RegistryLayout({children}:{children:ReactNode}){
  await connection();
  return children;
}
