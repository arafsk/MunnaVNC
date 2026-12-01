//! MunnaVNC backend: account service for the M4 cloud/teams milestone.
//! Self-hosted reference implementation (axum + SQLite).

pub mod auth;
pub mod db;
pub mod devices;
pub mod mfa;
pub mod teams;
