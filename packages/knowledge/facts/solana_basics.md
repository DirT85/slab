# Solana basics

## What Solana is
Solana is a public blockchain: a shared record of accounts and transactions that thousands of computers keep in sync. It is known for being fast and cheap. Anatoly Yakovenko described its design in a 2017 whitepaper, and Solana's mainnet beta launched in March 2020. Its native coin is SOL.

## Why people use Solana
People use Solana because it is fast and fees are tiny, so it works well for everyday apps. It is used for trading tokens on decentralized exchanges, payments and stablecoins like USDC, NFTs and games, and launching new tokens and memecoins.

## SOL versus other tokens
SOL is Solana's native coin, built into the network itself, and it is the only thing that can pay fees. Every other token, such as USDC or a memecoin, is an SPL token created with the SPL Token program and has its own mint account.

## What pump.fun is
Pump.fun is a popular Solana website where anyone can launch a new memecoin in minutes for very little SOL. Because launching is so easy, thousands of tokens appear every day and most of them lose almost all their value. Treat new launches as very risky and scan a token before buying.

## What a blockchain is
A blockchain is a shared ledger. Instead of one company keeping the records, many independent computers keep copies and agree on every change. New transactions are grouped into blocks, and each block points to the one before it, so past records are very hard to change.

## What SOL is
SOL is Solana's native coin. It pays transaction fees, pays the deposit (rent) that keeps accounts open, and can be staked with validators to help secure the network. One SOL is split into 1,000,000,000 lamports, so a lamport is the smallest unit of SOL. Lamports are named after computer scientist Leslie Lamport.

## Transaction fees
Every Solana transaction pays a small fee in SOL. The base fee is 5,000 lamports (0.000005 SOL) per signature. Users can add an optional priority fee to get processed faster when the network is busy. Fees are usually a tiny fraction of a cent.

## What a wallet is
A wallet is an app or device that holds your keys. Your public key is your address, which you can share so people can send you tokens. Your private key, or the seed phrase that creates it, is what signs transactions. Popular Solana wallets include Phantom, Solflare and Backpack, and hardware wallets like Ledger keep keys offline.

## Keeping your private key safe
Never share your seed phrase or private key with anyone, not even support staff; real support will never ask for it. Write the seed phrase on paper and keep it somewhere safe and offline. Do not store it in screenshots, email or cloud notes. Use a hardware wallet for large amounts, and keep a separate wallet for trying new apps.

## What a token is
A token on Solana is a digital asset made with the SPL Token program. Each token has a mint account that records its total supply and its authorities. The mint authority can create more tokens, and the freeze authority can freeze people's token accounts. Your balance of a token lives in a token account that belongs to your wallet.

## What a validator does
A validator is a computer that runs Solana's software. Validators receive transactions, check them, build blocks when it is their turn as leader, and vote on which blocks are valid. People can stake SOL with validators, and validators earn rewards for keeping the network running honestly.

## How Solana is so fast
Solana uses Proof of History, a cryptographic clock that puts events in order, together with Proof of Stake voting. Leaders take turns producing blocks in slots of about 400 milliseconds, and transactions that touch different accounts can run in parallel.

## Accounts and programs
On Solana everything is an account: wallets, tokens and programs. Programs are Solana's smart contracts, usually written in Rust, often with the Anchor framework. Programs hold no state of their own; they read and write data in other accounts. Accounts pay a refundable rent deposit in SOL to stay open.

## Devnet, testnet and mainnet
Mainnet beta is the real Solana network, where SOL has real value. Devnet is a free practice network for developers, and its SOL comes from a faucet and is worth nothing. Testnet is where validators test new software versions.

## What staking is
Staking means delegating your SOL to a validator to help secure the network. You keep ownership of your SOL and earn rewards, usually several percent a year. Unstaking finishes at the end of the current epoch, which can take up to about two days, before the SOL is free to move again.

## What an NFT is
An NFT is a token with a supply of one, so each one is unique. NFTs on Solana usually point to metadata such as a name and an image, and are often used for art, collectibles and tickets.

## What a rug pull is
A rug pull is a scam where the people behind a token take the money and disappear. They might sell a huge stash of tokens all at once, pull out the liquidity so nobody can sell, or use a mint authority to print new tokens and dump them.

## Staying safe from rug pulls
Before buying a new token, check a few things. Has the mint authority been revoked, so nobody can print more? Is there a freeze authority that could lock your tokens? Do a few wallets hold most of the supply? Is the liquidity locked or burned? Is the team anonymous and promising guaranteed gains? Only spend what you can afford to lose. SLAB's /scan tool checks many of these signs for you.

## Common scams
Watch out for fake airdrops, look-alike websites and links sent in direct messages (DMs); it is not safe to click them. Wallet drainer sites ask you to sign a transaction that hands over your tokens. Never sign something you do not understand, never type your seed phrase into a website, and double-check every web address.

## Block explorers
A block explorer is a website for looking up any Solana address, token or transaction. Solana Explorer, Solscan and SolanaFM are popular ones. Everything on Solana is public, so anyone can check a token's supply, holders and history there.

## Anchor basics
Anchor is a framework for building Solana programs. It provides account checks, program structure and an interface description (IDL) that helps clients interact with a program.

## Jupiter and DEX swaps
A decentralized exchange swaps tokens using on-chain liquidity. Jupiter searches available swap routes and returns a quote; the received amount can change before a swap lands.

## Liquidity pools
A liquidity pool holds token reserves used for swaps. A thin pool can move sharply when someone trades, so pool liquidity matters alongside token price.

## USDC and stablecoins
USDC is a stablecoin issued by Circle and available natively on Solana. It is designed to maintain a dollar value, but a stablecoin is still a token, not SOL.

## Priority fees in practice
A priority fee is an optional extra SOL fee that improves a transaction's chance of landing when demand is high. It adds to the base fee; paying one does not guarantee success.

## Compressed NFTs
Compressed NFTs use state compression and Merkle trees to lower the on-chain storage cost of large NFT collections. Reading or transferring one may require proof data from an RPC provider.

## Phantom basics
Phantom is a self-custodial wallet available as a browser extension and mobile app. Your recovery method controls access; Phantom support cannot recover it for you.

## Bonding curves on launchpads
A bonding curve is a pricing rule where a token's quoted price changes as tokens are bought or sold. A launchpad can use it before a token trades in a regular liquidity pool.

## Reading a Solscan token page
Search for a token's mint address on Solscan. The token page shows supply, transfers and a holders tab with token account, owner address and share of total supply. Check the mint address so similarly named tokens do not get mixed up.

## What holders percentage means
A holder percentage is a token balance divided by total token supply. A top-ten percentage sums ten ranked token accounts or owners, depending on the source; pools and exchanges can appear in that list, so it does not prove ten people control those tokens.
