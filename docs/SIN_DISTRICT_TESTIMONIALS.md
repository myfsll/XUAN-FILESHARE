# SIN DISTRICT — Automatic Transaction Testimonials

The testimonial publisher is an additive part of the existing KiPay QRIS payment flow. It uses the existing SQLite database and does not create or replace payment transactions.

## Admin setup

1. Add the SIN DISTRICT bot as an administrator to the channel that you own.
2. Grant the bot permission to post messages.
3. In a private chat with the bot, run:

   `/settestichannel -1001234567890`

   Replace the example ID with your own channel ID. The ID is stored in the existing `settings` table under `district_testimonial_channel_id`.

4. Run `/testichannel` to verify channel access and posting permission.
5. Run `/testimoni` to publish a clearly labelled sample message. It does not create or modify an order.

Use `/deltestichannel` to remove the destination after confirming the prompt.

## Publication lifecycle

- The existing webhook validates the signed delivery, checks its timestamp and event, fetches the transaction from KiPay, and validates the paid amount against the stored payment.
- Only a gateway-verified `paid` payment belonging to a valid SIN DISTRICT order can be published.
- The publisher uses the buyer profile saved in the existing database, the order items, the verified payment amount, and the payment timestamp formatted in `Asia/Jakarta`.
- BORONG VIP products are included in one message. Product count is the number of distinct order items, not the total quantity.
- Each order has one row in `district_testimonial_publications`, keyed by `order_ref`. The row records publication status, channel ID, Telegram message ID, publication time, attempts, and the last error.
- Publication errors are isolated from fulfilment. The normal paid-order delivery continues even if Telegram testimonial publication fails.
- Failed publications are retried by a background worker approximately every 60 seconds, up to 10 automatic attempts. Admins can also run `/retrytestimoni ORDER_ID`; this command requires the local payment status to be `paid` and refuses an already published order.
- If payment is verified before a destination channel is configured, the order is recorded as pending. After setting the channel, the retry worker can publish it.

## Operational requirements and delivery semantics

The bot must remain an administrator with posting permission in the configured channel. If access is removed, publication is marked failed and retried.

The database claim and unique order key prevent duplicate posts from repeated webhooks and concurrent handlers. Telegram's `sendMessage` API does not provide a client idempotency key. A Telegram network timeout therefore produces `UNKNOWN` rather than an automatic retry, because Telegram may already have accepted the message. A process crash during the send window can leave `SENDING`. In either ambiguous state, inspect the channel before any recovery action; blind resend could duplicate the post. Definite failures are marked `FAILED` and can be retried safely.

The legacy `/district_testimonial ORDER_ID` command remains available for displaying the older internal testimonial record. The new public-channel workflow is managed by `/testimoni` and `/retrytestimoni`.
