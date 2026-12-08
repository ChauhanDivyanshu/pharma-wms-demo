import { useState } from "react";

import { useMutation } from "@tanstack/react-query";

import { api } from "../../services/api";

import { PageTitle } from "../../components/common/PageTitle";
import { errorMessage } from "../../utils/errorMessage";

export function Account({username,onPasswordChanged}:{username:string;onPasswordChanged:()=>void}) {
  const [currentPassword,setCurrentPassword]=useState("");
  const [newPassword,setNewPassword]=useState("");
  const [confirmPassword,setConfirmPassword]=useState("");
  const [message,setMessage]=useState("");
  const change=useMutation({mutationFn:async()=>api.post("/auth/change-password",{current_password:currentPassword,new_password:newPassword}),onSuccess:()=>{setMessage("Password changed. Please sign in again with your new password.");setCurrentPassword("");setNewPassword("");setConfirmPassword("");window.setTimeout(onPasswordChanged,1200);},onError:e=>setMessage(errorMessage(e))});
  return <section className="content"><PageTitle eyebrow="USER SECURITY" title="My account" caption={`Signed in as ${username}. Update your password regularly.`}/>
    <article className="card pad company-card"><div className="eyebrow">WAREHOUSE OWNER</div><h2>Care Formulation Labs Pvt. Ltd.</h2><p>Pharmaceutical distribution and healthcare products · serving customers since 2010.</p><address>E-673, DSIIDC Industrial Area, Narela, Delhi 110040, India</address><div className="company-links"><a href="mailto:cfllabs@gmail.com">cfllabs@gmail.com</a>{["+91 11 4787 8729","+91 81787 27347","+91 98108 80627","+91 88827 92648"].map(phone=><a key={phone} href={`tel:${phone.replace(/[^\d+]/g,"")}`}>{phone}</a>)}</div></article>
    <article className="card pad account-card"><form onSubmit={event=>{event.preventDefault();if(newPassword!==confirmPassword){setMessage("New password and confirmation must match.");return;}if(newPassword.length<12){setMessage("Use at least 12 characters for the new password.");return;}change.mutate();}}>
      <label className="block-label">Current password<input type="password" autoComplete="current-password" value={currentPassword} onChange={event=>setCurrentPassword(event.target.value)} required/></label>
      <label className="block-label">New password<input type="password" autoComplete="new-password" minLength={12} value={newPassword} onChange={event=>setNewPassword(event.target.value)} required/></label>
      <label className="block-label">Confirm new password<input type="password" autoComplete="new-password" minLength={12} value={confirmPassword} onChange={event=>setConfirmPassword(event.target.value)} required/></label>
      <button className="button primary" disabled={change.isPending}>{change.isPending?"Updating…":"Change password"}</button>
      {message&&<div className={message.startsWith("Current password")||message.startsWith("Request")?"notice error":"notice"}>{message}</div>}
    </form></article>
  </section>;
}
