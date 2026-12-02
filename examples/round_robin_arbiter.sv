`timescale 1ns/1ps

module round_robin_arbiter #(
    parameter int N = 4
) (
    input  logic         clk,
    input  logic         rst_n,
    input  logic [N-1:0] req,
    output logic [N-1:0] grant,
    output logic         gnt_valid
);
    logic [$clog2(N)-1:0] ptr;
    logic [N-1:0]         next_grant;
    integer i;
    integer idx;
    reg found;

    always_comb begin
        next_grant = '0;
        found = 1'b0;
        for (i = 0; i < N; i = i + 1) begin
            idx = (ptr + i) % N;
            if (!found && req[idx]) begin
                next_grant[idx] = 1'b1;
                found = 1'b1;
            end
        end
    end

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            ptr       <= '0;
            grant     <= '0;
            gnt_valid <= 1'b0;
        end else begin
            grant     <= next_grant;
            gnt_valid <= |next_grant;
            for (i = 0; i < N; i = i + 1) begin
                if (next_grant[i]) begin
                    ptr <= (i + 1) % N;
                end
            end
        end
    end
endmodule
