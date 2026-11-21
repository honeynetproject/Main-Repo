-- PostgreSQL database dump
-- Dumped from database version 15.6 (Debian 15.6-0+deb12u1)
-- Dumped by pg_dump version 15.6 (Debian 15.6-0+deb12u1)

SET statement_timeout = 0;
SET client_encoding = 'UTF8';
SET standard_conforming_strings = on;

CREATE TABLE public.users (
    id integer NOT NULL,
    email character varying(255) NOT NULL,
    password_hash character varying(255) NOT NULL,
    role character varying(32) DEFAULT 'user'::character varying NOT NULL,
    created_at timestamp without time zone NOT NULL
);

CREATE TABLE public.api_keys (
    id integer NOT NULL,
    user_id integer NOT NULL,
    token character varying(128) NOT NULL
);

COPY public.users (id, email, password_hash, role, created_at) FROM stdin;
1	admin@example.com	$2y$10$cdpdecoyDB01xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx	admin	2023-02-11 09:14:02
2	ops@example.com	$2y$10$cdpdecoyDB02xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx	admin	2023-02-11 09:20:45
3	j.miller@example.org	$2y$10$cdpdecoyDB03xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx	user	2023-05-03 16:41:17
4	s.ng@example.org	$2y$10$cdpdecoyDB04xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx	user	2023-07-22 11:02:58
5	billing@example.net	$2y$10$cdpdecoyDB05xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx	billing	2024-01-08 08:30:00
\.

COPY public.api_keys (id, user_id, token) FROM stdin;
1	1	cdpdecoy-DB06-synthetic-api-token-0001
2	5	cdpdecoy-DB07-synthetic-api-token-0002
\.

-- PostgreSQL database dump complete
