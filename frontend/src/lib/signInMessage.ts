/** HMS-R023: how sign-in details reach a member of staff, and what really happened to the message. */
export type SendVia = 'sms' | 'whatsapp' | 'none'
export const SEND_VIA: [SendVia, string][] = [['sms', 'SMS'], ['whatsapp', 'WhatsApp'], ['none', 'Show to me only']]

/** `sent` is the vendor's acceptance, not proof that it arrived. */
export type DeliveryStatus = 'sent' | 'failed' | 'not_configured' | 'no_phone' | 'not_requested'
